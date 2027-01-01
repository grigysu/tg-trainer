# Slides In, Lesson Out

A Telegram bot that prepares lessons with a local language model

Grigor Grigoryan · Natural Language Processing · December 2026

## 1. The idea

A teacher who already has slides still has to decide what to say in which minute, invent an exercise and find something for students to read afterwards. My bot prepares a draft of all that. The teacher sends a PDF or PPTX and answers four questions: how long the lesson is, who it is for, in which language, and where to email it. A minute or two later the draft is in the chat. It is emailed only after the teacher has read it and agreed.

The text comes from a 12B model that runs on my own graphics card. A model of this size explains things well, but I can't trust it to add up minutes, cite slide numbers or remember web addresses. So I divided the work: **the model writes, and ordinary code checks everything that can be checked exactly.** Most of the design follows from this one rule.

## 2. How it is built

```
Telegram  <->  bot.py  <->  session  <->  workflow  <->  Gemma in llama.cpp
                                             |
                             slides,  web search,  email,  run log
```

Every conversation is a small state machine. The bot waits for slides, collects the details, works, shows a preview and waits for approval. A table in the code says which state may follow which, and "sent" can only follow "approved". If the plan or the address changes after approval, the bot goes back to the preview, and the buttons under the old preview stop working.

The steps always run in the same order, because that makes a failed run easy to trace. Inside a step the model decides: what to search for, which results are worth keeping, and what is wrong with its own plan.

| | Gemma writes | Code takes care of |
|---|---|---|
| Reading the slides | title and summary | joining PDF pages that belong to one slide |
| Finding the concepts | concepts, prerequisites, terms | removing slide numbers that don't exist |
| Searching the web | three queries, then a choice of results by number | opening every page and dropping dead links |
| Planning the lesson | goals, timed parts, exercises | the shape of the answer (JSON, forced by the server) |
| Correcting the plan | a list of problems and a new version | minutes, order, missing parts, repeated text, given-away answers |
| Drafting the email | subject and body | refusing placeholders and links |
| Translating | the Armenian text | alphabet, language and length |

When there are problems, the plan is rewritten. After each rewrite, code scales the minutes to fit and removes slide numbers that don't exist. The plan is rewritten a second time only if another exact check still fails.

## 3. Why Gemma

I run the model with llama.cpp (build 13805), because vLLM has no native Windows version. Both servers speak the OpenAI format, so moving to vLLM should only mean changing the address and model name in `.env`. I haven't tried it.

I compared two models that fit on a 16 GB card. I gave both the same lecture, which is not part of this repository, and asked for 45 minutes in two languages, using the first version of my prompts.

| | Gemma 4 12B | Qwen3.5 9B |
|---|---|---|
| File | Google's own QAT version, Q4_0, 6.98 GB | Unsloth UD-Q6_K_XL, 8.76 GB |
| Speed | 76 tokens/s | 84 tokens/s |
| Whole run | 123 s | 149 s |
| English plan | varied parts, two exercise scenarios | one paragraph used twice, an answer shown to students |
| Armenian | wrong words, mixed alphabets | better grammar, invented terms, one made-up title |

I chose Gemma because its plans were better and its file is smaller. It gets 16,384 tokens of context per request and handles two requests at a time. The last two rows come from reading one run per model, so they are an impression and not a benchmark.

## 4. Talking to the model

All prompts are in `agents/prompts.py`. Four decisions mattered most.

The first was to stop parsing free text. Every answer follows a JSON schema that the server enforces. The second was to write and check the plan in English and translate it at the end, because then the checks compare text in one language only.

The third came from reading early plans, which gave students an exercise before showing them the slides they needed for it. The prompt now asks to teach first and practise after, and code checks the order too.

The fourth was about Armenian. The model mixed Cyrillic, Hebrew and even Chinese characters into Armenian words, for example "դասifikացում". The schema now accepts only words written fully in Armenian or fully in Latin letters. Technical terms stay in English with an Armenian ending, like "backbone-ը", because the model invented wrong translations for them.

## 5. What the bot can use

**Slides** are read with PyMuPDF. It gives the position of each word, and from that I rebuild lines and table rows and remove footers that repeat on most pages. Beamer saves a new page for every bullet that appears, so one test lecture had 39 pages but only 14 slides; pages with the same slide label are joined. To find the slide behind a statement I use BM25 over words and 4-letter pieces. Long decks are first shortened to one note per slide.

**Web search** uses the `ddgs` package, which asks DuckDuckGo and a few other search engines, and arXiv if every search fails. The model never writes an address itself. It picks the number of a result whose page the bot has just opened, so an invented link can't get into the list of links.

**Email** is sent over SMTP with TLS and an app password that is kept in `.env`. In test mode the message is saved to a file instead.

**The run log** records each step, how long it took and what went wrong. The user sees a short version with `/status`, and the full one is saved as JSON lines with email addresses masked.

The bot can also sit in a class chat, remember what is posted there and answer questions about it. That part grew large enough for its own reports: `docs/Class_Chat_Bot_Report.pdf` explains the ideas, and `docs/Technical_Report.md` the models, the search and the measurements.

Anyone can use the bot, but it prepares lessons for three people at a time, because one graphics card does all the work. Others are asked to wait until someone finishes or is quiet for ten minutes. Questions about notes are short, so they simply wait in line. The bot can also be limited to a list of Telegram IDs, which is safer once it sends real email.

## 6. How well it works

I tested everything with Gemma 4 12B on an RTX 5070 Ti (16 GB) with a Ryzen 7 7700 under Windows 11.

Three times I went all the way from a file to a finished package. I used `scripts/run_once.py` for this, which runs the same workflow without Telegram and saves the email to a file:

| | Slides and request | Time | Problems in the first draft, fixed before the preview |
|---|---|---|---|
| 1 | slides on search and sorting, made for this project, 12 slides (PDF), 45 min, English and Armenian | 126 s | 40 minutes instead of 45, an unclear instruction |
| 2 | the same slides, English only | 87 s | 38 minutes instead of 45, a wrong step in the worked example |
| 3 | a product management lecture, 32 slides (PPTX), 80 min, English | 83 s | 83 minutes instead of 80, no example |

The first two ran together and shared the card. The third lecture is not in this repository, and I ran it before the last small fixes. All three final plans had exact minutes, an example, an exercise with an answer and a recap, and the bot had opened all 11 links. The third run still taught me something: after one failed search it had added two arXiv papers that were off topic, and the text for students gave away an answer. Now arXiv is used only when all searches fail, and code removes such answers. The slides and the full package of the first run are in `examples/`.

Correcting the plan is the slowest step. In the first run it took 39 s, translation 36 s, planning 20 s, web search 17 s, the concepts 9 s, the summary 4 s and the email 2 s.

To see if the bot finds the right slide, there are 14 questions with known answers. The right slide came first for 13 of them and was in the first three for all (`python scripts/eval_retrieval.py examples/algorithms_slides.pdf`). The questions share words with the slides, so this test is an easy one.

The package marks where each statement comes from: the slides, the web, general knowledge or nowhere it could confirm. "Binary search requires the list to be sorted" is marked as coming from slides 4 and 12, and a sentence about halving the search space as coming from www.geeksforgeeks.org. The marking was tested with 12 statements, all claimed to be from the slides. The check accepted 3 of 4 true ones and none of the 4 unrelated ones, but also 3 of 4 false ones that used the slides' own words.

I also tried to break the bot. These situations are among the automatic tests (`python -m pytest`, 170 in total). The chat tests play the whole conversation, from the upload to the email, against a simulated Telegram server:

| What goes wrong | How the bot reacts |
|---|---|
| a text file, a damaged PDF or a scan without text | says what is wrong and keeps the earlier file |
| a missing or wrong email address | asks for it at approval, then asks for approval again |
| `/send` before approval | refuses and shows the preview |
| the web search fails | finishes without links and says so |
| the model server is off | says so and keeps the slides |
| Telegram loses a message during the work | finishes the package and says how to see it |

Before handing in, I had the code reviewed once more with an AI assistant. It found problems that I had not thought of. For example, a person who left a chat could still take a quiz about it, and one damaged web page could stop a whole lesson plan. 22 tests were added for them. All 22 failed with the old code and pass now.

In the class chat part, the right place in the notes reached the model for 47 of 48 questions on Armenian articles; searching only by the question's own words gave 34. In a made-up Armenian class chat, 15 of 16 questions were answered correctly, and all 4 questions without an answer were refused.

## 7. What it can't do yet

Armenian is the weakest part. The text is readable, but someone has to correct it, and the package says so. In the sample, "lecture" became the German word "Vorlesung" (the prompt now names the right word), and "15 searches" in the exercise became "15 Linear search", which changes the meaning. A better model would help here more than anything else. In a first test, Ayb 9B, which was made for Armenian, translated the plan with fewer wrong words, but it wrote a worse plan itself. So the next step is to let Gemma plan and Ayb translate. The results are in section 7 of the technical report.

The check of sources shows where a statement belongs, not whether it is true, so a false sentence in the slides' own words can pass. The plan is also reviewed by the same small model that wrote it. It misses some problems and sometimes reports ones that aren't there.

Pictures in uploaded slides are not read; the bot only lists the slides that contain nothing else. Slide search works within one language, which is one more reason to do the work in English. Finally, sessions are kept in memory, so after a restart the slides have to be uploaded again.

## 8. What I used

The assignment pointed to the ArmLLM materials on agents (github.com/osoblanco/ArmLLM). The models are google/gemma-4-12B-it-qat-q4_0-gguf and unsloth/Qwen3.5-9B-GGUF from Hugging Face, both under Apache 2.0. The software is llama.cpp, python-telegram-bot, PyMuPDF (AGPL), python-pptx, ddgs, httpx and Beautiful Soup. I made the sample slides for this project, because the real lectures I tested with belong to other people. The code and the text of this report were drafted with an AI coding assistant.
