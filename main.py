import os, json, re
import asyncpg
import google.generativeai as genai
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import httpx

app = FastAPI(title="SOPForge API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

DATABASE_URL = os.getenv("DATABASE_URL", "")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")

def get_db_url():
    return DATABASE_URL.split("?")[0]

async def get_conn():
    return await asyncpg.connect(get_db_url(), ssl="require")

async def call_ai(prompt: str) -> str:
    try:
        genai.configure(api_key=GEMINI_KEY)
        model = genai.GenerativeModel("gemini-2.0-flash")
        resp = model.generate_content(prompt)
        return resp.text
    except Exception:
        pass
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENROUTER_KEY}"},
                json={"model": "anthropic/claude-3-haiku", "messages": [{"role": "user", "content": prompt}]},
                timeout=30
            )
            return r.json()["choices"][0]["message"]["content"]
    except Exception:
        pass
    return "Unable to generate SOP at this time. Please try again."

@app.on_event("startup")
async def startup():
    conn = await get_conn()
    await conn.execute("""
        CREATE SCHEMA IF NOT EXISTS sopforge;
        CREATE TABLE IF NOT EXISTS sopforge.sops (
            id SERIAL PRIMARY KEY,
            title VARCHAR(500) NOT NULL,
            description TEXT,
            category VARCHAR(100) DEFAULT 'General',
            content TEXT NOT NULL,
            steps_count INTEGER DEFAULT 0,
            status VARCHAR(20) DEFAULT 'active',
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS sopforge.generations (
            id SERIAL PRIMARY KEY,
            sop_id INTEGER REFERENCES sopforge.sops(id) ON DELETE CASCADE,
            input_text TEXT NOT NULL,
            generated_at TIMESTAMPTZ DEFAULT NOW()
        );
    """)
    count = await conn.fetchval("SELECT COUNT(*) FROM sopforge.sops")
    if count == 0:
        sample_sops = [
            ("Employee Onboarding Process", "HR",
             "How to onboard a new team member",
             """# Employee Onboarding SOP

## Overview
Standard procedure for onboarding new employees to ensure a smooth first week and successful integration into the team.

## Steps

**Step 1: Pre-Arrival Setup**
- Create company email account and set up workstation
- Prepare access credentials for all required systems
- Assign onboarding buddy from the same team
- Send welcome email with first-day instructions

**Step 2: Day 1 Welcome**
- Conduct office/virtual tour
- Introduce to all team members
- Review company policies and employee handbook
- Complete all HR paperwork and compliance documents

**Step 3: System Access**
- Grant access to project management tools (Jira, Linear, etc.)
- Set up communication channels (Slack, Teams)
- Provide access to documentation and knowledge base
- Configure development or work environment

**Step 4: Training Schedule**
- Schedule product demos with each team
- Assign onboarding tasks for the first week
- Set up recurring 1:1 meetings with manager
- Review role-specific documentation and responsibilities

**Step 5: 30-Day Check-in**
- Review progress on all assigned tasks
- Gather feedback on onboarding experience
- Address knowledge or access gaps
- Set clear 60/90-day goals

## ⚠️ Important Notes
- All system access must be logged in the IT ticketing system
- Employee must sign NDA before receiving any sensitive access
- HR documents must be completed within 3 business days of start date

## Best Practices
- Assign a dedicated buddy for the first 2 weeks
- Schedule daily check-ins during the first week
- Provide written summaries of all verbal instructions
- Create a structured 30-60-90 day plan before Day 1""", 5),
            ("Customer Support Escalation", "Support",
             "Process for escalating complex customer issues",
             """# Customer Support Escalation SOP

## Overview
This procedure ensures complex customer issues are escalated efficiently to minimize resolution time and maintain customer satisfaction.

## Steps

**Step 1: Initial Triage**
- Log the issue in the support ticketing system with full details
- Assess severity: Low / Medium / High / Critical
- Check knowledge base for known solutions or workarounds
- Attempt first-level resolution (maximum 15 minutes)

**Step 2: Escalation Decision**
- If unresolved after 15 minutes, initiate escalation
- Notify customer of escalation via email with expected timeframe
- Assign to Tier 2 support specialist
- Update ticket status to "Escalated"

**Step 3: Tier 2 Investigation**
- Review full ticket history and customer account details
- Attempt to replicate the issue in a test environment
- Consult internal documentation and known issues list
- Engage engineering team if software bug is suspected

**Step 4: Resolution & Communication**
- Document the solution clearly in the knowledge base
- Send resolution steps to customer with confirmation request
- Confirm the issue is fully resolved with customer
- Close ticket and record total resolution time

## ⚠️ Important Notes
- Critical issues must be escalated within 5 minutes of identification
- Always update the customer every 2 hours during active investigation
- Never promise a specific fix time without engineering confirmation

## Best Practices
- Use empathetic, clear language in all customer communications
- Document every action taken in the ticket for future reference
- Always ask if the customer needs anything else before closing""", 4),
        ]
        for title, category, desc, content, steps in sample_sops:
            await conn.execute(
                "INSERT INTO sopforge.sops (title, category, description, content, steps_count) VALUES ($1,$2,$3,$4,$5)",
                title, category, desc, content, steps
            )
    await conn.close()

class GenerateRequest(BaseModel):
    title: str
    description: str
    category: Optional[str] = "General"
    input_text: str

class SOPUpdate(BaseModel):
    title: Optional[str] = None
    category: Optional[str] = None
    status: Optional[str] = None

@app.get("/health")
async def health():
    return {"status": "ok", "service": "sopforge-api"}

@app.get("/api/stats")
async def stats():
    conn = await get_conn()
    total = await conn.fetchval("SELECT COUNT(*) FROM sopforge.sops")
    active = await conn.fetchval("SELECT COUNT(*) FROM sopforge.sops WHERE status='active'")
    gens = await conn.fetchval("SELECT COUNT(*) FROM sopforge.generations")
    categories = await conn.fetch(
        "SELECT category, COUNT(*) as count FROM sopforge.sops GROUP BY category ORDER BY count DESC LIMIT 5"
    )
    await conn.close()
    return {
        "total_sops": total,
        "active_sops": active,
        "total_generations": gens,
        "top_categories": [dict(r) for r in categories]
    }

@app.get("/api/sops")
async def list_sops(category: Optional[str] = None):
    conn = await get_conn()
    if category:
        rows = await conn.fetch(
            "SELECT id,title,category,description,steps_count,status,created_at FROM sopforge.sops WHERE category=$1 ORDER BY created_at DESC",
            category
        )
    else:
        rows = await conn.fetch(
            "SELECT id,title,category,description,steps_count,status,created_at FROM sopforge.sops ORDER BY created_at DESC"
        )
    await conn.close()
    return [dict(r) for r in rows]

@app.get("/api/sops/{sop_id}")
async def get_sop(sop_id: int):
    conn = await get_conn()
    row = await conn.fetchrow("SELECT * FROM sopforge.sops WHERE id=$1", sop_id)
    await conn.close()
    if not row:
        raise HTTPException(404, "SOP not found")
    return dict(row)

@app.post("/api/generate")
async def generate_sop(req: GenerateRequest):
    prompt = f"""You are an expert business process analyst. Generate a comprehensive, professional Standard Operating Procedure (SOP) document.

Title: {req.title}
Category: {req.category}
Process Description: {req.description}
Input/Context: {req.input_text}

Generate a complete SOP in Markdown format with:
1. ## Overview section (2-3 sentences)
2. ## Steps — at least 5 numbered steps, each with bold title and 3-4 sub-bullet points
3. ## ⚠️ Important Notes section (warnings, compliance requirements, deadlines)
4. ## Best Practices section (3-4 points)

Make it professional, specific, and immediately actionable."""

    content = await call_ai(prompt)
    steps_count = len(re.findall(r'\*\*Step \d+', content))
    if steps_count == 0:
        steps_count = len(re.findall(r'^\d+\.', content, re.MULTILINE))

    conn = await get_conn()
    sop_id = await conn.fetchval(
        "INSERT INTO sopforge.sops (title,category,description,content,steps_count) VALUES ($1,$2,$3,$4,$5) RETURNING id",
        req.title, req.category, req.description, content, max(steps_count, 3)
    )
    await conn.execute(
        "INSERT INTO sopforge.generations (sop_id,input_text) VALUES ($1,$2)",
        sop_id, req.input_text
    )
    await conn.close()
    return {"id": sop_id, "title": req.title, "content": content, "steps_count": max(steps_count, 3)}

@app.patch("/api/sops/{sop_id}")
async def update_sop(sop_id: int, update: SOPUpdate):
    conn = await get_conn()
    if update.title:
        await conn.execute("UPDATE sopforge.sops SET title=$1, updated_at=NOW() WHERE id=$2", update.title, sop_id)
    if update.category:
        await conn.execute("UPDATE sopforge.sops SET category=$1, updated_at=NOW() WHERE id=$2", update.category, sop_id)
    if update.status:
        await conn.execute("UPDATE sopforge.sops SET status=$1, updated_at=NOW() WHERE id=$2", update.status, sop_id)
    row = await conn.fetchrow("SELECT * FROM sopforge.sops WHERE id=$1", sop_id)
    await conn.close()
    return dict(row)

@app.delete("/api/sops/{sop_id}")
async def delete_sop(sop_id: int):
    conn = await get_conn()
    await conn.execute("DELETE FROM sopforge.sops WHERE id=$1", sop_id)
    await conn.close()
    return {"deleted": True}
