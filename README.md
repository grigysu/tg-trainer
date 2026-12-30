# Slides In, Lesson Out

A Telegram bot that turns lecture slides into a lesson package: summary, concept map, timed plan, exercises with answers, checked web links and an email with the PDF attached. The text is written by a **local** language model. Nothing is emailed until you approve the preview.

```
upload slides -> /plan -> 4 questions -> research, plan, revision -> preview -> Approve -> /send
```

## Setup

You need Python 3.11 or newer and a llama.cpp or vLLM server. Tested on Windows 11 with an RTX 5070 Ti (16 GB).

**1. Install**

```
git clone https://github.com/grigysu/tg-trainer.git
cd tg-trainer
python -m venv .venv
.venv\Scripts\activate          (Linux and macOS: source .venv/bin/activate)
pip install -r requirements.txt
```

**2. Start the local model**

Download llama.cpp build b13805 or newer from its [releases page](https://github.com/ggml-org/llama.cpp/releases). For an NVIDIA card on Windows take both `llama-...-bin-win-cuda-13.5-x64.zip` and `cudart-llama-bin-win-cuda-13.5-x64.zip`, and unpack them into `llama.cpp/`. Put the model file into `models/`. Then:

```
.\scripts\start_llm.ps1
```

This runs the exact command used for the report:

```
llama-server --model models/gemma-4-12b-it-qat-q4_0.gguf --ctx-size 32768 --n-gpu-layers 99 --parallel 2 --host 127.0.0.1 --port 8080 --mmproj models/mmproj-gemma-4-12b-it-qat-q4_0.gguf --image-min-tokens 1120 --image-max-tokens 1120
```

| | |
|---|---|
| Model | [google/gemma-4-12B-it-qat-q4_0-gguf](https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf), file `gemma-4-12b-it-qat-q4_0.gguf`, 6.98 GB |
| Picture reader | `mmproj-gemma-4-12b-it-qat-q4_0.gguf` from the same page, 175 MB. Optional, only for pictures in the notes |
| Quantization | Q4_0, trained for it by Google (QAT) |
| Context | 16,384 tokens per request, 2 requests at a time (32,768 in total) |
| Speed | about 76 tokens per second on an RTX 5070 Ti |

**3. Create the bot**

Copy `.env.example` to `.env`. Get a token from [@BotFather](https://t.me/BotFather) and put it into `TELEGRAM_BOT_TOKEN`.

```
python bot.py
```

The bot is open to everyone (`ALLOWED_TELEGRAM_IDS=*`) and helps three people at a time (`MAX_USERS=3`), because one GPU runs the model. Others are asked to wait; questions about notes wait in line instead. A place is free again when a person sends the email, discards the package or is quiet for `SEAT_MINUTES=10`. Their slides and package are kept until the bot restarts.

To make it private, put Telegram IDs into `ALLOWED_TELEGRAM_IDS`, separated by commas. If you leave it empty, the bot tells each person their ID.

**4. Turn on email**

With `EMAIL_DRY_RUN=true` the bot saves each email to `data/outbox/` instead of sending it, so you can try everything first. For real email with Gmail, create an [app password](https://myaccount.google.com/apppasswords), fill in `SMTP_USER` and `SMTP_PASSWORD`, and set `EMAIL_DRY_RUN=false`. While the bot is open to everyone, anyone can then send email from your account, so make it private first.

**5. Collect course notes (optional)**

The bot can sit in class chats, lecture channels and private groups, collect what is posted there and answer questions from it. It is made for Armenian first, also in Latin letters; English and Russian work too.

1. Download the model that finds notes by meaning into `models/`: [snowflake-arctic-embed-l-v2.0-f16.gguf](https://huggingface.co/Casual-Autopsy/snowflake-arctic-embed-l-v2.0-gguf), 1.16 GB. Start it in a second terminal with `.\scripts\start_embeddings.ps1`. Without it the bot searches by words only, which finds less.
2. For Armenian quizzes, put `index.dic` and `index.aff` of the [spelling dictionary](https://github.com/wooorm/dictionaries/tree/main/dictionaries/hy) (2.2 MB) into `models/hy-dictionary/`. With it the bot drops questions with words that do not exist.
3. Add the bot to a chat. For a group, first turn off its group privacy in @BotFather (`/setprivacy`). Make it an administrator without extra rights, because Telegram guarantees the membership check only then. It never writes in the chat.
4. Write a question to the bot in a private chat, no command needed. The button under the answer shows the original posts as they were sent, with albums and titles in place.
5. Telegram shows bots only new posts. For older ones, export the chat in Telegram Desktop as JSON and run `python scripts/import_chat.py <export folder>`.

**Who sees what.** Every chat is stored once, whoever added the bot. Only people who are in the chat at that moment can ask about it. `/chats` lists the chats you share with the bot and switches each one on or off for your own answers. To collect only your own chats, put your Telegram ID into `NOTES_OWNER_IDS` instead of `*`.

**What it reads.** Messages, photos, scans, PDF, PPTX, DOCX, EPUB, HTML, notebooks and text files up to 20 MB. Photos and scans need the picture reader from step 2. A message like "3. Bayes theorem" becomes the title of what follows. Small talk is dropped. A photo that cannot be read, like most handwriting, is linked to its chapter with a short description.

**When many people ask,** questions wait in line and are answered in order. Telegram keeps unread posts for 24 hours, so a bot that is off for longer misses some.

## Commands

| Command | What it does |
|---|---|
| `/start`, `/help` | Introduction, commands and limits |
| `/plan` | Makes the package. Asks for minutes, audience, language and email |
| `/plan 45 \| 3rd-year students \| both \| name@example.com` | The same in one line. Language is English, Armenian or both |
| `/research`, `/research topic` | 3 to 5 checked links for the slides or for a topic |
| `/status` | File, state, last steps with times, last error |
| `/send`, `/send new@address.com` | Sends the approved package. A new address needs a new approval |
| `/ask question` | Answers from the notes of your group, with links to the posts |
| any question | The same without a command |
| `/chats` | The chats you share with the bot, what is in them, on or off |
| `/notes` | Topics in the notes, and files that could not be read |
| `/quiz`, `/quiz 10` | A quiz about the notes. Asks for the length, the chats, and all topics or your own list. During the quiz, messages are about the question on the screen and nothing is searched; `/ask` still searches all notes |

## How it works

```
bot.py                  Telegram messages and buttons, moves the session between states
config.py               settings from .env
llm_backend.py          generate(messages, temperature, max_tokens) for llama.cpp or vLLM
agents/state.py         the states and which one may follow which
agents/orchestrator.py  the workflow and the exact checks
agents/librarian.py     the notes agent: reads posts, finds topics, answers questions
agents/question_line.py the line for questions when the model is busy
agents/prompts.py       all prompts and JSON shapes
agents/render.py        Markdown, PDF, Telegram preview, email text
tools/slides.py         tool 1: slide parsing and retrieval
tools/web_search.py     tool 2: web search with opened links
tools/email.py          tool 3: email over SMTP
tools/run_log.py        tool 4: log for /status and data/logs
quiz_chat.py            the quiz in Telegram: dialogue, polls, score
agents/quiz.py          writes quiz questions from the notes and checks them
tools/notes.py          tool 5: lasting store of course notes (SQLite)
tools/note_search.py    search in the notes: rankings, fusion, reading around
tools/originals.py      shows the posts behind an answer as they were sent
tools/embeddings.py     vectors from the embedding model
tools/spelling.py       finds Armenian words that do not exist
tools/word_index.py     word search (BM25) for slides and notes
scripts/run_once.py     the workflow without Telegram
scripts/import_chat.py  adds older posts of a chat
evaluation/             questions and scripts behind the numbers in the notes report
```

States: waiting for slides → slides loaded → collecting details → working → preview → approved → sent. "Sent" can only be reached from "approved", and any change to the plan or the address goes back to the preview.

**Switching to vLLM.** Both servers use the OpenAI format, so only `.env` changes:

```
vllm serve <model> --max-model-len 16384 --port 8000
LLM_BASE_URL=http://127.0.0.1:8000/v1
LLM_MODEL=<model>
```

The bot was tested with llama.cpp only.

## Report and sample

The design report is in [docs/Teaching_Bot_Homework_Report.md](docs/Teaching_Bot_Homework_Report.md). The report on the notes search, with the research behind each decision, is in [docs/Notes_Search_Report.md](docs/Notes_Search_Report.md). A generated package is in [examples/sample_output.md](examples/sample_output.md), made from [examples/algorithms_slides.pdf](examples/algorithms_slides.pdf). To make one from your own slides without Telegram:

```
python scripts/run_once.py slides.pdf --minutes 45 --audience "3rd-year students" --language both --out data/run
```

## Tests

```
python -m pytest
```

They need no model, network or Telegram account. They cover the full chat from upload to email, bad files, a missing address, failed web search and a stopped model server.
