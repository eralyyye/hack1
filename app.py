import os
import re
import json
import sqlite3
import logging
from datetime import datetime
from typing import Dict, List, Tuple, Optional

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

try:
    from openai import OpenAI
except Exception:
    OpenAI = None

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()
}
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
DB_PATH = os.getenv("DB_PATH", "invision_scout.db")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

QUESTIONS = [
    "Өзің бастама көтеріп жасаған бір ісің туралы айт.",
    "Қиындыққа тап болған кезде оны қалай шештің?",
    "Неге дәл inVision U-ға түскің келеді?",
    "Қоғамға қандай өзгеріс әкелгің келеді?",
    "Соңғы 1–2 жылда өзіңде қандай өсу байқадың?",
]

INTRO_TEXT = (
    "Сәлем! Бұл — *InVision Scout AI* бот prototype-ы.\n\n"
    "Бот сенен бірнеше screening сұрақтарын сұрайды. Жауаптар admissions screening үшін жиналады."
    " Бұл құрал соңғы шешім шығармайды — тек комиссияға көмектеседі.\n\n"
    "Жауап беруді бастау үшін /apply жібер."
)


class DB:
    def __init__(self, path: str):
        self.path = path
        self._init_db()

    def connect(self):
        return sqlite3.connect(self.path)

    def _init_db(self):
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    school_grade TEXT,
                    city TEXT,
                    school TEXT,
                    consent INTEGER DEFAULT 0,
                    current_step INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'idle',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS answers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id INTEGER NOT NULL,
                    question_index INTEGER NOT NULL,
                    question_text TEXT NOT NULL,
                    answer_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(candidate_id) REFERENCES candidates(id)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS analyses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id INTEGER NOT NULL,
                    final_score REAL NOT NULL,
                    motivation_score REAL NOT NULL,
                    leadership_score REAL NOT NULL,
                    growth_score REAL NOT NULL,
                    impact_score REAL NOT NULL,
                    communication_score REAL NOT NULL,
                    authenticity_score REAL NOT NULL,
                    recommendation TEXT NOT NULL,
                    explanation TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(candidate_id) REFERENCES candidates(id)
                )
                """
            )
            conn.commit()

    def get_or_create_candidate(self, update: Update) -> int:
        user = update.effective_user
        now = datetime.utcnow().isoformat()
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM candidates WHERE telegram_id = ?", (user.id,))
            row = cur.fetchone()
            if row:
                cur.execute(
                    "UPDATE candidates SET username=?, updated_at=? WHERE id=?",
                    (user.username, now, row[0]),
                )
                conn.commit()
                return row[0]
            cur.execute(
                """
                INSERT INTO candidates (telegram_id, username, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (user.id, user.username, now, now),
            )
            conn.commit()
            return cur.lastrowid

    def get_candidate(self, candidate_id: int) -> Optional[sqlite3.Row]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM candidates WHERE id = ?", (candidate_id,))
            return cur.fetchone()

    def get_candidate_by_telegram(self, telegram_id: int) -> Optional[sqlite3.Row]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM candidates WHERE telegram_id = ?", (telegram_id,))
            return cur.fetchone()

    def update_candidate_fields(self, candidate_id: int, **fields):
        if not fields:
            return
        fields["updated_at"] = datetime.utcnow().isoformat()
        keys = list(fields.keys())
        values = [fields[k] for k in keys]
        set_clause = ", ".join([f"{k} = ?" for k in keys])
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE candidates SET {set_clause} WHERE id = ?",
                (*values, candidate_id),
            )
            conn.commit()

    def clear_answers(self, candidate_id: int):
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM answers WHERE candidate_id = ?", (candidate_id,))
            cur.execute("DELETE FROM analyses WHERE candidate_id = ?", (candidate_id,))
            conn.commit()

    def add_answer(self, candidate_id: int, q_idx: int, q_text: str, answer: str):
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO answers (candidate_id, question_index, question_text, answer_text, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (candidate_id, q_idx, q_text, answer, datetime.utcnow().isoformat()),
            )
            conn.commit()

    def get_answers(self, candidate_id: int) -> List[sqlite3.Row]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM answers WHERE candidate_id = ? ORDER BY question_index ASC",
                (candidate_id,),
            )
            return cur.fetchall()

    def save_analysis(self, candidate_id: int, result: Dict):
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM analyses WHERE candidate_id = ?", (candidate_id,))
            cur.execute(
                """
                INSERT INTO analyses (
                    candidate_id, final_score, motivation_score, leadership_score,
                    growth_score, impact_score, communication_score,
                    authenticity_score, recommendation, explanation, evidence_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate_id,
                    result["final_score"],
                    result["motivation_score"],
                    result["leadership_score"],
                    result["growth_score"],
                    result["impact_score"],
                    result["communication_score"],
                    result["authenticity_score"],
                    result["recommendation"],
                    result["explanation"],
                    json.dumps(result["evidence"], ensure_ascii=False),
                    datetime.utcnow().isoformat(),
                ),
            )
            conn.commit()

    def get_analysis(self, candidate_id: int) -> Optional[sqlite3.Row]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM analyses WHERE candidate_id = ? ORDER BY id DESC LIMIT 1",
                (candidate_id,),
            )
            return cur.fetchone()

    def list_candidates_with_scores(self) -> List[sqlite3.Row]:
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """
                SELECT c.id, c.full_name, c.city, c.school_grade, c.status,
                       a.final_score, a.recommendation, a.created_at as analyzed_at
                FROM candidates c
                LEFT JOIN analyses a ON a.candidate_id = c.id
                ORDER BY COALESCE(a.final_score, 0) DESC, c.id ASC
                """
            )
            return cur.fetchall()


db = DB(DB_PATH)


class Analyzer:
    @staticmethod
    def _normalize_score(val: float) -> float:
        return max(0.0, min(10.0, round(val, 1)))

    def analyze(self, profile: Dict, answers: List[str]) -> Dict:
        if OPENAI_API_KEY and OpenAI is not None:
            try:
                return self._analyze_with_openai(profile, answers)
            except Exception as e:
                logger.warning("OpenAI analysis failed, falling back to rules: %s", e)
        return self._analyze_rule_based(profile, answers)

    def _analyze_rule_based(self, profile: Dict, answers: List[str]) -> Dict:
        text = "\n".join(answers).lower()
        words = re.findall(r"\w+", text, flags=re.UNICODE)
        word_count = len(words)

        leadership_keywords = [
            "ұйымдастыр", "жетек", "лидер", "команда", "бастама", "инициатив",
            "managed", "led", "organized", "team", "project", "club"
        ]
        growth_keywords = [
            "үйрен", "қател", "дамы", "өст", "тәжірибе", "қиын", "improved",
            "learned", "grew", "mistake", "challenge", "growth"
        ]
        motivation_keywords = [
            "мақсат", "арман", "қалаймын", "ықпал", "өзгеріс", "mission",
            "goal", "future", "impact", "why", "motivation"
        ]
        impact_keywords = [
            "көмект", "волонтер", "жоба", "community", "people", "students",
            "society", "problem", "solve", "helped"
        ]

        def hits(keywords: List[str]) -> int:
            return sum(1 for k in keywords if k in text)

        leadership = 4 + hits(leadership_keywords) * 0.8
        growth = 4 + hits(growth_keywords) * 0.7
        motivation = 4 + hits(motivation_keywords) * 0.7
        impact = 4 + hits(impact_keywords) * 0.7

        communication = 5.0
        if word_count > 120:
            communication += 1.5
        if word_count > 220:
            communication += 1.0
        if any(len(a.split()) > 18 for a in answers):
            communication += 0.5

        authenticity = 7.0
        generic_patterns = [
            "i am highly motivated",
            "since childhood",
            "i believe that this opportunity",
            "мен өте мотивациялымын",
            "мен осы мүмкіндік маған",
        ]
        if any(p in text for p in generic_patterns):
            authenticity -= 1.5
        if word_count < 80:
            authenticity -= 1.0
        if re.search(r"\b(chatgpt|ai generated|generated by ai)\b", text):
            authenticity -= 2.0

        # small bonus for concrete numbers/examples
        if re.search(r"\b\d+\b", text):
            leadership += 0.4
            impact += 0.4
            authenticity += 0.3

        leadership = self._normalize_score(leadership)
        growth = self._normalize_score(growth)
        motivation = self._normalize_score(motivation)
        impact = self._normalize_score(impact)
        communication = self._normalize_score(communication)
        authenticity = self._normalize_score(authenticity)

        final_score = round(
            (motivation * 0.25 + leadership * 0.25 + growth * 0.20 + impact * 0.15 + communication * 0.10 + authenticity * 0.05) * 10,
            1,
        )

        if final_score >= 85:
            recommendation = "Strong shortlist"
        elif final_score >= 70:
            recommendation = "Recommended for committee review"
        elif final_score >= 55:
            recommendation = "Potential candidate, needs deeper human review"
        else:
            recommendation = "Low current fit, preserve for future outreach"

        evidence = []
        if hits(leadership_keywords) >= 2:
            evidence.append("Кандидат бастама немесе командамен жұмыс туралы нақты айтқан.")
        if hits(growth_keywords) >= 2:
            evidence.append("Өсу, қателіктен үйрену немесе қиындықты жеңу сигналдары бар.")
        if hits(motivation_keywords) >= 2:
            evidence.append("inVision U-ға түсу себебі мен мақсаты анық көрінеді.")
        if hits(impact_keywords) >= 2:
            evidence.append("Қоғамға әсер немесе басқа адамдарға көмектесу туралы айтылған.")
        if authenticity < 6:
            evidence.append("Жауаптарда шаблонға ұқсас тұстар бар, интервьюде нақтылау керек.")
        if not evidence:
            evidence.append("Жауаптардан базалық мотивация мен даму сигналдары көрінеді.")

        explanation = (
            f"Кандидаттың жалпы бағасы {final_score}/100. Ең күшті жақтары: мотивация {motivation}/10, "
            f"лидерлік әлеует {leadership}/10, даму траекториясы {growth}/10. "
            "Бұл нәтиже тек screening recommendation болып саналады; соңғы шешімді комиссия қабылдайды."
        )

        return {
            "final_score": final_score,
            "motivation_score": motivation,
            "leadership_score": leadership,
            "growth_score": growth,
            "impact_score": impact,
            "communication_score": communication,
            "authenticity_score": authenticity,
            "recommendation": recommendation,
            "explanation": explanation,
            "evidence": evidence,
        }

    def _analyze_with_openai(self, profile: Dict, answers: List[str]) -> Dict:
        client = OpenAI(api_key=OPENAI_API_KEY)
        responses_text = "\n".join(
            [f"Q{i+1}: {answer}" for i, answer in enumerate(answers)]
        )
        prompt = f"""
You are an admissions screening assistant for inVision U.
Analyze the candidate profile and answers. This is NOT a final decision system.
Return only valid JSON with these keys:
- motivation_score (0-10)
- leadership_score (0-10)
- growth_score (0-10)
- impact_score (0-10)
- communication_score (0-10)
- authenticity_score (0-10)
- recommendation (one short sentence)
- explanation (2-3 sentences)
- evidence (array of 3-5 short bullet strings)

Important rules:
- Do not use sensitive demographic assumptions.
- Treat the result as decision support only.
- If the text feels generic or overly polished, lower authenticity_score slightly and mention interview validation.

Profile:
{json.dumps(profile, ensure_ascii=False)}

Answers:
{responses_text}
""".strip()
        response = client.responses.create(
            model=OPENAI_MODEL,
            input=prompt,
            temperature=0.2,
        )
        content = response.output_text
        data = json.loads(content)
        final_score = round(
            (
                float(data["motivation_score"]) * 0.25
                + float(data["leadership_score"]) * 0.25
                + float(data["growth_score"]) * 0.20
                + float(data["impact_score"]) * 0.15
                + float(data["communication_score"]) * 0.10
                + float(data["authenticity_score"]) * 0.05
            ) * 10,
            1,
        )
        data["final_score"] = final_score
        return data


analyzer = Analyzer()


def is_admin(update: Update) -> bool:
    return update.effective_user.id in ADMIN_IDS


def format_result(candidate: sqlite3.Row, analysis: sqlite3.Row) -> str:
    evidence = json.loads(analysis["evidence_json"])
    evidence_text = "\n".join([f"• {x}" for x in evidence])
    return (
        f"*Candidate #{candidate['id']}*\n"
        f"Аты: {candidate['full_name'] or '-'}\n"
        f"Қала: {candidate['city'] or '-'}\n"
        f"Сынып/Жас: {candidate['school_grade'] or '-'}\n\n"
        f"*Final score:* {analysis['final_score']}/100\n"
        f"• Motivation: {analysis['motivation_score']}/10\n"
        f"• Leadership: {analysis['leadership_score']}/10\n"
        f"• Growth: {analysis['growth_score']}/10\n"
        f"• Impact: {analysis['impact_score']}/10\n"
        f"• Communication: {analysis['communication_score']}/10\n"
        f"• Authenticity: {analysis['authenticity_score']}/10\n\n"
        f"*Recommendation:* {analysis['recommendation']}\n\n"
        f"*Explanation:*\n{analysis['explanation']}\n\n"
        f"*Evidence:*\n{evidence_text}\n\n"
        "_Бұл нәтиже тек screening recommendation. Соңғы шешімді комиссия қабылдайды._"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db.get_or_create_candidate(update)
    await update.message.reply_text(INTRO_TEXT, parse_mode=ParseMode.MARKDOWN)


async def apply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    candidate_id = db.get_or_create_candidate(update)
    db.clear_answers(candidate_id)
    db.update_candidate_fields(candidate_id, current_step=-1, status="applying", consent=0)
    context.user_data.clear()
    await update.message.reply_text(
        "Жауаптар screening мақсатында өңделеді. Жүйе final admission decision шығармайды.\n\n"
        "Келіссең, `ИӘ` деп жаз.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def myresult(update: Update, context: ContextTypes.DEFAULT_TYPE):
    candidate = db.get_candidate_by_telegram(update.effective_user.id)
    if not candidate:
        await update.message.reply_text("Алдымен /apply арқылы өтінімді баста.")
        return
    analysis = db.get_analysis(candidate["id"])
    if not analysis:
        await update.message.reply_text("Нәтиже әлі дайын емес. Алдымен сұрақтарға жауап беріп шық.")
        return
    await update.message.reply_text(
        format_result(candidate, analysis), parse_mode=ParseMode.MARKDOWN
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "/start — ботты бастау\n"
        "/apply — өтінімді бастау\n"
        "/myresult — өз нәтижеңді көру\n"
        "/help — көмек\n\n"
        "Admin commands:\n"
        "/list — кандидаттар тізімі\n"
        "/candidate <id> — нақты кандидат нәтижесі\n"
        "/export — CSV экспорт"
    )
    await update.message.reply_text(text)


async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.message.reply_text("Бұл команда тек admin үшін.")
        return
    rows = db.list_candidates_with_scores()
    if not rows:
        await update.message.reply_text("Кандидаттар әлі жоқ.")
        return
    lines = ["*Candidates:*\n"]
    for r in rows[:50]:
        score = r["final_score"] if r["final_score"] is not None else "-"
        rec = r["recommendation"] or "-"
        lines.append(f"#{r['id']} | {r['full_name'] or '-'} | {score} | {rec}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def candidate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.message.reply_text("Бұл команда тек admin үшін.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Қолдану: /candidate 3")
        return
    cid = int(context.args[0])
    candidate = db.get_candidate(cid)
    if not candidate:
        await update.message.reply_text("Кандидат табылмады.")
        return
    analysis = db.get_analysis(cid)
    if not analysis:
        await update.message.reply_text("Бұл кандидат үшін analysis әлі жоқ.")
        return
    await update.message.reply_text(
        format_result(candidate, analysis), parse_mode=ParseMode.MARKDOWN
    )


async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.message.reply_text("Бұл команда тек admin үшін.")
        return
    rows = db.list_candidates_with_scores()
    export_path = "export_candidates.csv"
    with open(export_path, "w", encoding="utf-8") as f:
        f.write("candidate_id,full_name,city,school_grade,status,final_score,recommendation\n")
        for r in rows:
            vals = [
                str(r["id"]),
                (r["full_name"] or "").replace(",", " "),
                (r["city"] or "").replace(",", " "),
                (r["school_grade"] or "").replace(",", " "),
                (r["status"] or "").replace(",", " "),
                str(r["final_score"] or ""),
                (r["recommendation"] or "").replace(",", " "),
            ]
            f.write(",".join(vals) + "\n")
    await update.message.reply_document(document=open(export_path, "rb"))


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    candidate_id = db.get_or_create_candidate(update)
    candidate = db.get_candidate(candidate_id)
    text = (update.message.text or "").strip()

    if candidate["status"] != "applying":
        await update.message.reply_text("Өтінімді бастау үшін /apply жібер.")
        return

    step = candidate["current_step"]

    if step == -1:
        if text.lower() not in {"иә", "иа", "yes", "agree", "келісемін"}:
            await update.message.reply_text("Жалғастыру үшін `ИӘ` деп жаз.", parse_mode=ParseMode.MARKDOWN)
            return
        db.update_candidate_fields(candidate_id, consent=1, current_step=-2)
        await update.message.reply_text("Аты-жөніңді жаз:")
        return

    if step == -2:
        db.update_candidate_fields(candidate_id, full_name=text, current_step=-3)
        await update.message.reply_text("Сыныбыңды немесе жасыңды жаз:")
        return

    if step == -3:
        db.update_candidate_fields(candidate_id, school_grade=text, current_step=-4)
        await update.message.reply_text("Қалаңды/аймағыңды жаз:")
        return

    if step == -4:
        db.update_candidate_fields(candidate_id, city=text, current_step=-5)
        await update.message.reply_text("Мектебіңнің атын жаз:")
        return

    if step == -5:
        db.update_candidate_fields(candidate_id, school=text, current_step=0)
        await update.message.reply_text(f"1/{len(QUESTIONS)}. {QUESTIONS[0]}")
        return

    if 0 <= step < len(QUESTIONS):
        db.add_answer(candidate_id, step, QUESTIONS[step], text)
        next_step = step + 1
        if next_step < len(QUESTIONS):
            db.update_candidate_fields(candidate_id, current_step=next_step)
            await update.message.reply_text(f"{next_step+1}/{len(QUESTIONS)}. {QUESTIONS[next_step]}")
            return

        db.update_candidate_fields(candidate_id, current_step=len(QUESTIONS), status="analyzing")
        await update.message.reply_text("Жауаптар қабылданды. Қазір screening analysis жасаймын...")

        candidate = db.get_candidate(candidate_id)
        answers = db.get_answers(candidate_id)
        profile = {
            "candidate_id": candidate["id"],
            "full_name": candidate["full_name"],
            "school_grade": candidate["school_grade"],
            "city": candidate["city"],
            "school": candidate["school"],
        }
        answer_texts = [a["answer_text"] for a in answers]
        result = analyzer.analyze(profile, answer_texts)
        db.save_analysis(candidate_id, result)
        db.update_candidate_fields(candidate_id, status="completed")

        analysis = db.get_analysis(candidate_id)
        await update.message.reply_text(
            format_result(candidate, analysis), parse_mode=ParseMode.MARKDOWN
        )
        return

    await update.message.reply_text("Белгісіз күй. /apply арқылы қайта бастап көр.")


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is required")

    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("apply", apply))
    application.add_handler(CommandHandler("myresult", myresult))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("list", list_cmd))
    application.add_handler(CommandHandler("candidate", candidate_cmd))
    application.add_handler(CommandHandler("export", export_cmd))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Bot started")
    application.run_polling()


if __name__ == "__main__":
    main()
