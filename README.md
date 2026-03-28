# InVision Scout AI Telegram Bot

Telegram bot prototype for the **inVision U** admissions screening hackathon case.

## What it does
- asks candidates 5 screening questions
- stores answers in SQLite
- analyzes answers with either:
  - **OpenAI API** if `OPENAI_API_KEY` is set, or
  - a built-in **rule-based fallback** if no API key is provided
- returns:
  - score breakdown
  - recommendation
  - explanation
  - evidence
- supports simple admin commands for reviewing candidates

## Important principle
This tool is **not** a final admission decision maker.
It is a **decision-support assistant** for the admissions committee.

## Commands
### Candidate
- `/start` — intro
- `/apply` — start application flow
- `/myresult` — show your screening result
- `/help` — help

### Admin
- `/list` — list candidates with scores
- `/candidate <id>` — show one candidate result
- `/export` — export CSV summary

## Setup
1. Create a Telegram bot with **BotFather** and get the token.
2. Copy `.env.example` to `.env`.
3. Fill in `BOT_TOKEN`.
4. Add your Telegram numeric ID to `ADMIN_IDS`.
5. Install dependencies:

```bash
pip install -r requirements.txt
```

6. Run the bot:

```bash
python app.py
```

## Environment variables
- `BOT_TOKEN` — Telegram bot token
- `ADMIN_IDS` — comma-separated Telegram user IDs for admin access
- `OPENAI_API_KEY` — optional; enables LLM-based analysis
- `OPENAI_MODEL` — optional; defaults to `gpt-4.1-mini`
- `DB_PATH` — optional; SQLite path

## Scoring dimensions
- Motivation — 25%
- Leadership — 25%
- Growth trajectory — 20%
- Impact / initiative — 15%
- Communication clarity — 10%
- Authenticity confidence — 5%

## Fairness and privacy
- the bot should not use sensitive demographic attributes for scoring
- the result is only a recommendation for human review
- final decision remains with the admissions committee
- social media scraping and invasive monitoring are out of scope

## Suggested demo flow
1. Candidate completes `/apply`
2. Bot asks 5 questions
3. Bot generates result
4. Admin runs `/list`
5. Admin opens `/candidate 1`
6. Admin exports CSV using `/export`

## Limitations
- built-in fallback is heuristic, not a trained model
- LLM output can be imperfect and should be reviewed
- authenticity flag is not proof of AI use
- intended for hackathon demo / prototype use
