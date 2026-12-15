import asyncio
import logging
import os
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    RateLimitError,
)

# --------------------------------------------------
# Configuration
# --------------------------------------------------
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
SAKANA_API_KEY = os.getenv("SAKANA_API_KEY")

API_BASE_URL = "https://api.sakana.ai/v1"
MODEL_NAME = "sakana-namazu"

# Keep the most recent 20 messages (10 user/assistant turns).
MAX_HISTORY_MESSAGES = 20
MAX_QUESTION_LENGTH = 4000
DISCORD_MESSAGE_LIMIT = 1850
MAX_COMPLETION_TOKENS = 2048

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_PATH = DATA_DIR / "conversations.db"

SYSTEM_PROMPT = (
    "あなたは親切で正確なAIアシスタントです。"
    "質問の意図を理解し、日本語を基本として、分かりやすく回答してください。"
)

# --------------------------------------------------
# Logging
# --------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("sakana-ai-bot")

BRAND_TEXT = "Made by @.walnu_"


def brand_text(value: str) -> str:
    text = str(value)
    return text if BRAND_TEXT in text else f"{text}\\n\\n{BRAND_TEXT}"


# --------------------------------------------------
# Database
# --------------------------------------------------
def initialize_database() -> None:
    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                user_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, position)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_conversations_user_position
            ON conversations(user_id, position)
            """
        )
    logger.info("Database initialized: %s", DATABASE_PATH)


def load_history(user_id: int) -> list[dict[str, str]]:
    with sqlite3.connect(DATABASE_PATH) as connection:
        rows = connection.execute(
            """
            SELECT role, content
            FROM conversations
            WHERE user_id = ?
            ORDER BY position DESC
            LIMIT ?
            """,
            (str(user_id), MAX_HISTORY_MESSAGES),
        ).fetchall()

    rows.reverse()
    return [{"role": role, "content": content} for role, content in rows]


def save_exchange(user_id: int, question: str, answer: str) -> None:
    with sqlite3.connect(DATABASE_PATH) as connection:
        next_position = connection.execute(
            "SELECT COALESCE(MAX(position), 0) FROM conversations WHERE user_id = ?",
            (str(user_id),),
        ).fetchone()[0]

        connection.executemany(
            """
            INSERT INTO conversations (user_id, position, role, content)
            VALUES (?, ?, ?, ?)
            """,
            [
                (str(user_id), next_position + 1, "user", question),
                (str(user_id), next_position + 2, "assistant", answer),
            ],
        )

        # Keep only the newest messages for this user.
        connection.execute(
            """
            DELETE FROM conversations
            WHERE user_id = ?
              AND position NOT IN (
                  SELECT position
                  FROM conversations
                  WHERE user_id = ?
                  ORDER BY position DESC
                  LIMIT ?
              )
            """,
            (str(user_id), str(user_id), MAX_HISTORY_MESSAGES),
        )


def delete_history(user_id: int) -> None:
    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute(
            "DELETE FROM conversations WHERE user_id = ?",
            (str(user_id),),
        )


# --------------------------------------------------
# Discord and Sakana AI clients
# --------------------------------------------------
if not DISCORD_TOKEN:
    raise RuntimeError("環境変数 DISCORD_TOKEN が設定されていません。")

if not SAKANA_API_KEY:
    raise RuntimeError("環境変数 SAKANA_API_KEY が設定されていません。")

ai_client = AsyncOpenAI(
    api_key=SAKANA_API_KEY,
    base_url=API_BASE_URL,
    # Do not retry exhausted-credit errors. They cannot be fixed by retrying.
    max_retries=0,
    timeout=60.0,
)

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

# Prevent overlapping history updates for the same Discord user.
user_locks: dict[int, asyncio.Lock] = {}
commands_synced = False


def get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in user_locks:
        user_locks[user_id] = asyncio.Lock()
    return user_locks[user_id]


async def ask_sakana(user_id: int, question: str) -> str:
    history = load_history(user_id)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": question})

    response = await ai_client.chat.completions.create(
        model=MODEL_NAME,
        messages=messages,
        temperature=0.7,
        max_tokens=MAX_COMPLETION_TOKENS,
    )

    answer = response.choices[0].message.content
    if not answer or not answer.strip():
        raise RuntimeError("Sakana AIから空の応答が返されました。")

    answer = answer.strip()
    save_exchange(user_id, question, answer)
    return answer


async def send_long_response(
    interaction: discord.Interaction,
    content: str,
) -> None:
    chunks = [
        content[index:index + DISCORD_MESSAGE_LIMIT]
        for index in range(0, len(content), DISCORD_MESSAGE_LIMIT)
    ]

    for index, chunk in enumerate(chunks):
        if index == 0:
            await interaction.followup.send(brand_text(brand_text(chunk)), ephemeral=True)
        else:
            await interaction.followup.send(brand_text(chunk), ephemeral=True)


# --------------------------------------------------
# Events
# --------------------------------------------------
@bot.event
async def on_ready() -> None:
    global commands_synced

    logger.info("Logged in as %s (%s)", bot.user, bot.user.id if bot.user else "unknown")

    if not commands_synced:
        try:
            synced = await bot.tree.sync()
            commands_synced = True
            logger.info("Synced %s application commands.", len(synced))
        except discord.HTTPException:
            logger.exception("Failed to sync application commands.")


# --------------------------------------------------
# Slash commands
# --------------------------------------------------
@bot.tree.command(name="ai", description="Sakana AIに質問します。")
@app_commands.describe(question="AIへの質問（最大4000文字）")
async def ai_command(
    interaction: discord.Interaction,
    question: str,
) -> None:
    if not question.strip():
        await interaction.response.send_message(
            brand_text("質問を入力してください。"),
            ephemeral=True,
        )
        return

    if len(question) > MAX_QUESTION_LENGTH:
        await interaction.response.send_message(
            brand_text(f"質問は{MAX_QUESTION_LENGTH}文字以内にしてください。"),
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    lock = get_user_lock(interaction.user.id)
    async with lock:
        try:
            answer = await ask_sakana(interaction.user.id, question.strip())
            await send_long_response(interaction, answer)

        except RateLimitError as error:
            error_text = str(error)
            logger.error("Sakana API rate/usage limit error: %s", error_text)

            if "usage_limit_reached" in error_text or "Prepaid credit balance" in error_text:
                message = (
                    "Sakana AIの利用可能なクレジット残高が不足しています。"
                    "Sakana AIのBilling画面で残高を確認してください。"
                )
            else:
                message = (
                    "Sakana AIの利用制限に達しました。"
                    "少し時間をおいてから再度お試しください。"
                )

            await interaction.followup.send(brand_text(message), ephemeral=True)

        except APIConnectionError:
            logger.exception("Could not connect to Sakana API.")
            await interaction.followup.send(
                brand_text("Sakana AI APIに接続できませんでした。時間をおいて再度お試しください。"),
                ephemeral=True,
            )

        except APIStatusError as error:
            logger.error(
                "Sakana API HTTP %s: %s",
                error.status_code,
                error.message,
            )
            await interaction.followup.send(
                brand_text(f"Sakana AI APIでエラーが発生しました（HTTP {error.status_code}）。"),
                ephemeral=True,
            )

        except Exception:
            logger.exception("Unexpected error while processing /ai.")
            await interaction.followup.send(
                brand_text("処理中に予期しないエラーが発生しました。管理者はBotのログを確認してください。"),
                ephemeral=True,
            )


@bot.tree.command(name="ai-reset", description="自分のAI会話履歴を削除します。")
async def ai_reset_command(interaction: discord.Interaction) -> None:
    lock = get_user_lock(interaction.user.id)
    async with lock:
        delete_history(interaction.user.id)

    await interaction.response.send_message(
        brand_text("あなたの会話履歴を削除しました。"),
        ephemeral=True,
    )


@bot.tree.command(name="ai-info", description="AIモデルの情報を表示します。")
async def ai_info_command(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        brand_text(f"**AIモデル:** {MODEL_NAME}\n"
        f"**API:** Sakana AI\n"
        "**会話履歴:** Discordユーザーごとに保存（全サーバー共通）\n"
        f"**保存上限:** 最新{MAX_HISTORY_MESSAGES}メッセージ"),
        ephemeral=True,
    )


# --------------------------------------------------
# Startup
# --------------------------------------------------
def main() -> None:
    initialize_database()
    bot.run(DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
