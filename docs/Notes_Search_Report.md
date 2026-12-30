# Asking a Class Chat

How the bot finds answers in Telegram notes, and why it works this way

Grigor Grigoryan · Natural Language Processing · 30 December 2026

The bot sits in a Telegram chat, remembers what people post and answers questions about it. This report explains how that works and what each decision is based on.

## 1. What it is for

A student adds the bot to a class chat, a lecture channel or a private group with notes. Later, anyone from that chat can write to the bot privately, ask something and get an answer together with the posts it came from.

I didn't want to build this around one chat. Some chats have titles and some don't. They contain small talk, replies, photos of a blackboard, handwriting, printed pages, PDFs and slides, on any subject. Armenian has to work best, followed by English and Russian, and Armenian in Latin letters has to work too, because that is how people write in chats.

## 2. The path of a question

```
a new post    ->  note, title or chatter?  ->  text  ->  pieces  ->  vectors  ->  SQLite
a question    ->  search words and topics  ->  four rankings  ->  one ranking  ->  answer with originals
```

The bot treats a chat like a book. Messages, the text in pictures and the pages of files are put one after another in the order they were sent, and a title message or a forum topic starts a new chapter. The text is then cut into pieces of up to 900 characters. Each piece remembers its chapter, date, file and page, so the original can always be shown.

When somebody asks a question, this happens:

1. Gemma writes search words in Armenian, English and Russian and picks up to three topics from the list of topics.
2. The bot ranks all pieces four times: by words (BM25), by the meaning of the question, by the meaning of the Armenian search words, and by the chosen topics.
3. The four rankings are combined by position with reciprocal rank fusion. The best 8 pieces always go to the model.
4. The space that is left, up to 12,000 characters, is filled with the text around those pieces. A short chapter is read whole.
5. Gemma gets this text, the list of topics and the two best original pictures or PDF pages. It names the excerpts that help, then writes the answer, and only then says whether the notes really contain it.
6. Code shows the answer only if it names excerpts that were actually given. A button shows the original posts.

The storage and the reading of files are in `tools/notes.py`, the search in `tools/note_search.py`, `tools/word_index.py` and `tools/embeddings.py`, and everything Gemma does in `agents/librarian.py`. The waiting line is in `agents/question_line.py`, and the scripts behind the numbers are in `evaluation/`.

### 2.1 An example
All examples in this report are copied from real runs. This one uses a made-up class chat about algorithms. First, Gemma decides what to keep:

| Message | In English | Decision |
|---|---|---|
| Բարև բոլորին 👋 | Hi everyone | dropped |
| Ժողովուրդ, երբ ա առաջին միջանկյալը? | Guys, when is the first midterm? | kept |
| նոյեմբերի 14-ին, 305 լսարանում | On 14 November, in room 305 (a reply) | kept |
| shat mersi | Thanks a lot | dropped |
| inch lezvov karanq grenq? | Which language can we write it in? | kept |
| Python kam C++ | Python or C++ (a reply) | kept |

Then a student asks "erb a mijankyaly?", which is "when is the midterm?" in Latin letters.

Gemma writes the Armenian search word "միջանկյալ", which is right. But it misunderstands the question: its English words are "intermediate, median, middle value", and it picks the topics "Sorting" and "Problem solving algorithms". The letters of the question itself match nothing, because the chat uses the Armenian alphabet. The meaning of the question and the Armenian search word both put the two messages about the midterm on top. In the combined ranking they stay first and second, and the pages about sorting come after them.

Gemma reads these pieces and answers: "Առաջին միջանկյալը կլինի նոյեմբերի 14-ին, 305 լսարանում" (the first midterm will be on 14 November, in room 305). The button under the answer shows the original reply. One of the four rankings was wrong here, and the others corrected it.

## 3. Why it works this way

### 3.1 Why search at all
My first real chat has only about 25,000 tokens, and Anthropic suggests putting everything into the prompt when it is under 200,000 [1]. The paper "Don't Do RAG" makes a similar case for small collections [2]. I still chose search. One request on my card has room for 16,384 tokens, other chats can be far larger, and each answer has to point to its exact source. Long prompts have a weakness too: models use what stands in the middle less well [3]. I kept a small version of the idea, which is that a chapter is read whole whenever it fits.

### 3.2 Words and meaning
The first version searched only by words, with 4-letter pieces for Armenian endings and a translation of the question by Gemma. It failed when the question used other words than the notes. "What is the four-velocity?" didn't find the chapter about exactly that.

Embeddings help here, because they compare meaning. In one well-known study they beat BM25 by 9 to 19 points in finding the right passage among the first 20 [4]. Words are still better for names and numbers, and Anthropic measured 49% fewer failed searches when it combined BM25 with embeddings that know their context [1]. I use both. In the test in section 4 the right piece now reaches the model for 47 of 48 questions, up from 34.

These questions were asked about the physics chat from section 4, which has Armenian titles and Russian pages. The numbers show at which place the right chapter first appears, and a dash means that it wasn't found:

| Question | Right chapter | Its own words | Also translated | Meaning | All four |
|---|---|---|---|---|---|
| What is the four-velocity and what is its square? | 7. Քառաչափ արագություն | – | 1 | 1 | **1** |
| How much slower does a moving clock run? | 3. Սեփական ժամանակ | – | 8 | 1 | **1** |
| Ո՞ր մեծությունները չեն փոխվում, երբ դաշտը դիտում ենք այլ համակարգից (Which quantities stay the same when we look at the field from another frame?) | 15. Դաշտի ինվարիանտներ | – | 1 | 26 | **1** |
| Can we change the potentials without changing the fields? | 12. Տրամաչափային ինվարիանտություն | – | 6 | 1 | **2** |

The moving clock is found by meaning, because the chapter is called "Proper time" and the question doesn't use that term. In the third question the meaning fails and the words save it. The last one shows that the mix has a price: meaning alone would have been first.

### 3.3 The embedding model
Embedding models differ a lot in how well they handle Armenian. ArmBench-TextEmbed [5, 6] measures how often the right text is among the first 20:

| Model | Armenian | Size here |
|---|---|---|
| **Snowflake Arctic Embed L v2.0** [7] | **0.92** | 1.16 GB |
| Metric-AI armenian-text-embeddings-2-large [5] | 0.88 | 1.13 GB |
| Qwen3-Embedding-4B | 0.68 | not tested |
| Qwen3-Embedding-0.6B | 0.52 | not tested |
| EmbeddingGemma 300M | 0.03 | not tested |

The benchmark comes from Metric-AI, who made the second model, and still puts another model first. I compared the top two on the questions from section 4 and they were almost equal. I took Snowflake because it was slightly better in Armenian, reads up to 8,192 tokens instead of 512 and has the Apache 2.0 license. Another model can be set in `.env`.

### 3.4 Why not FAISS
FAISS is made for very large collections, where it saves time by searching approximately. A chat has hundreds or thousands of pieces. At this size one matrix product in numpy compares the question with every piece and misses none, and the vectors can stay in the same SQLite file as the text. I would reconsider this at hundreds of thousands of pieces.

### 3.5 Short messages need their surroundings
"0.5" or "14 November, room 305" says nothing on its own. Anthropic solves this by letting a model write a short explanation for each piece before it is embedded [1]. That means a model call for every piece, and Telegram already knows most of the context. So code adds it: the chapter title, the file name and, for a reply, the message it answers. This is also why a title counts as part of every picture below it.

For example, the reply about the programming language is stored like this:

```
inch lezvov karanq grenq?       (the question it answers, added by code)
Python kam C++                  (the message itself)
```

When someone asks "Ինչ լեզվով կարելի է գրել տնայինը" (in which language can we write the homework), the bot answers "Տնային աշխատանքը կարելի է գրել Python կամ C++ լեզվերով" and points to that message. "Python kam C++" alone doesn't say that it is about homework.

### 3.6 What starts a chapter
At first, a pause of 30 minutes started a new section. That was a mistake, because people post one lecture over several hours or even days. Now only titles and forum topics start a chapter, and a pause is just a new line. If someone sends the title after the pictures, the bot recognises that when nothing follows it.

The same page can belong to two titles. At first the bot skipped the second copy as a duplicate, and the second title lost part of its content. Now the page counts under both titles but is read only once.

### 3.7 Search small, read large
A sentence often continues in the next picture, so a single piece is rarely enough to answer from. But when I added whole chapters around every hit, long chapters around wrong hits filled the prompt and pushed the right piece out. Now the best 8 pieces go in first, and only then the text around them, starting with the best.

### 3.8 The list of topics
Search finds details but doesn't see the whole. When I asked how many topics my notes had, the bot said 5, because it had seen only a few excerpts. There were 26.

RAPTOR answers such questions with a tree of summaries [8], but in a chat that tree would have to be updated again and again as people post. I use something simpler, like the contents page of a book. Every post belongs to a title or gets a topic, and Gemma sees the list of them twice: when it decides where to search and when it answers. If there are more than 80, a first search picks the ones it can choose from. When it answers, it always gets the total number, and the names are cut off after about 3,000 characters. Asked "How many topics are in my notes?" about the same chat, the bot now says "There are 26 topics in total in your notes."

### 3.9 Pictures
Pictures can be embedded directly, as in ColPali [9], or turned into text. I turn them into text with Gemma's own picture reader. Everything can then be searched in one way, and the 16 GB card doesn't have to hold a third model. Because reading makes mistakes, the original picture still goes to the model with the question. On five questions this gave cleaner formulas and cost about 2,000 tokens more.

### 3.10 Handwriting and blackboards
Gemma can't read real handwriting. On one page it invented a formula and repeated it until it ran out of space, and all the pictures behind that page had to wait. Such a loop is easy to recognise: only 3% of its three-word groups are different, while in 100 readable pictures it was at least 78%.

A photo like this now gets a short description, written with the help of its chapter title and the posts above and below it. The bot marks it as a description, never quotes formulas from it and tells people to look at the photo. All 9 handwritten pages in my test chat are linked this way. The descriptions are rough. Some name the right subject and others stay general.

One of them says: "The page contains handwritten physics notes and sketches regarding electric fields and potentials for various charge distributions, including cylinders and spheres." I compared it with the photo, and it is right. Another page got only "handwritten mathematical derivations involving vector calculus", which would fit many pages.

### 3.11 What to keep
The bot used to drop every message under 60 characters. But "0.5" can be the answer to a question, so length says little. Gemma now reads the messages as a conversation and decides. When it keeps an answer, the question is kept too.

Some cases are open to debate. In the class chat it kept "Let's meet in the library at 5", but dropped "vaxy das ka?" and "chka, dasaxosy hivand a" (is there a class tomorrow? no, the lecturer is ill). That was useful for a day and useless a week later.

### 3.12 Look first, judge last
For a while Gemma said "not in the notes" although the right messages were in front of it. The reason was the order of the answer format: it had to fill in `found` first, before looking at anything. I moved that field to the end, after the excerpts and the answer. The question about the midterm, asked in Armenian, was then answered, and questions without an answer were still refused.

### 3.13 One copy of each chat
Suppose F and S each use three chats and two of them are the same. The bot then stores four chats and not six, because each chat is stored once, whoever added the bot. For every question it asks Telegram which chats the person is in at that moment. Someone who joins can search everything collected so far without any new processing, and someone who leaves loses access at once. With `/chats` a person can switch a chat off for their own answers.

Telegram guarantees this check only when the bot is an administrator of the chat. If the check fails, the bot refuses.

### 3.14 Waiting in line
One graphics card answers two requests at a time. When more people ask, they see their place in line and are answered in order, with at most three waiting questions per person. Lesson plans take minutes, so for them the limit of three people stays.

### 3.15 Showing the originals
The first button sent every source as a new photo with a label above it: chapter, file and date. With four or five sources this was hard to read, and it no longer looked like the notes it came from. Now the bot writes one line, "Sources", and Telegram copies the posts themselves below it. Titles come first, albums stay together and the order is the same as in the chat. The labels weren't needed, because the answer already lists its sources. For a PDF the bot sends the file and then the pages it used.

Copying is also faster, because nothing is uploaded: six posts took 0.2 seconds, against 1.3 seconds for the saved files. The saved files are still there for posts that were deleted, for chats that forbid copying and for imported posts.

I changed this after the button failed in real use. The connection to Telegram was lost for a moment and the bot gave up at once. Now it tries to connect again, and if that doesn't help, it says so and the button stays.

### 3.16 A quiz about the notes
NotebookLM can turn sources into a quiz, and I wanted the same for a class chat. Google describes what its quiz offers, like difficulty, hints and explanations with citations [11], but not how the questions are made. So I followed two papers.

Search needs a question, and a quiz has none. Savaal, a system from MIT, therefore first collects the main ideas of a document, finds the passages for each of them and only then writes questions. For long documents, experts who had a preference chose it 6.5 times as often as one big prompt [12]. My bot already has a list of topics, so it goes from topic to topic and reads two or three neighbouring pages for each. This way a quiz covers the whole chat and not only its longest part.

A small model also writes bad questions. Wei et al. let it write more than needed and then answer its own questions, and keep only those it is sure about [13]. I do the same. Gemma writes two questions per topic and solves them twice without seeing the key, with the answers in a different order, and it may name several right answers. In my first test 9 of 16 questions passed. At least four of the others had a second answer that was arguably right too. "Which way does the Poynting vector point?" had the answer "along the wave", but "perpendicular to H" is also true. In later runs 16 of 28 passed.

Armenian needed one more check. Gemma sometimes writes words that only look Armenian, so I added a spelling dictionary with 68,000 basic words and rules for their endings [14]. It doesn't know many loanwords, not even "վեկտոր" (vector). I collected 815 of those from Wikipedia articles, and words that people typed in the chat count as known too. Of 40 questions made without this check, 22 had two or more unknown words. Now the first try for a topic allows none, and each new try allows one more, so that a subject with rare terms still gets its questions. In a test, 8 finished questions had no unknown word at all. The price is time: a question takes about 25 seconds now, about twice as long as before, so the bot writes the next ones while the student answers.

`/quiz` asks how many questions, which chats and which topics. A student can send their own list, for example the questions for an exam. The first version then made a mistake: I asked for quantum computers, which aren't in my notes, and got a question about the energy of a field. The search always finds something. Now Gemma first says what each excerpt is about and which ones teach the topic. In a test with 8 topics from my notes and 8 others it was right 16 times, and the bot lists the missing ones at the end.

The questions are Telegram's own quiz polls, which show at once whether an answer is right. After a wrong answer the bot explains it, offers the original page and waits. At the end it shows the score and can repeat what was missed.

At first, a message typed during a quiz was searched in all notes, like any other question. That failed in my own test: I asked something in English about the question in front of me, and the search knew nothing about that question. Now every message during a quiz is about the quiz, and nothing is searched. The bot explains, translates the question or says why an answer is wrong, in the language of the message. As long as a question is open, Gemma gets neither the right answer nor the page, because it let the answer slip out when it had the page. If the student asks for the answer, code sends a fixed reply. In a test with 14 messages in English, Armenian, Latin letters and Russian, every reply was in the right language.

## 4. Does it find the right place?

I used Gemma 4 12B (QAT, Q4_0) and Snowflake Arctic L v2 (f16) in llama.cpp b13805 on an RTX 5070 Ti, with two sets of notes.

The first is made of 43 Armenian Wikipedia articles on biology, physics, history, economics, computing and culture, put together as one chat without titles: 1,273 pieces. There are 36 questions in Armenian, 6 in Armenian with Latin letters and 6 in English or Russian. A piece counts as right if it comes from the right article and, for many questions, contains the answer.

The second is a real physics group with 26 Armenian titles and photos of a Russian book: 164 pieces and 17 questions. Here a piece has to come from the right chapter.

Each cell shows how often the right piece was first, in the best 3 and in the best 8. The best 8 are what the model reads.

| Search by | Armenian (36) | Latin letters (6) | English, Russian (6) | Physics chat (17) |
|---|---|---|---|---|
| words of the question | 23 / 26 / 30 | 1 / 1 / 2 | 2 / 2 / 2 | 4 / 5 / 6 |
| words, also translated | 25 / 30 / 32 | 3 / 3 / 5 | 6 / 6 / 6 | 5 / 13 / 14 |
| meaning of the question (Snowflake) | 27 / 33 / 36 | 1 / 2 / 3 | 6 / 6 / 6 | 12 / 15 / 15 |
| meaning of the Armenian search words (Snowflake) | 25 / 33 / 36 | 5 / 6 / 6 | 6 / 6 / 6 | 10 / 10 / 14 |
| **all four rankings, Snowflake (used)** | **30 / 34 / 35** | **3 / 4 / 6** | **6 / 6 / 6** | **14 / 16 / 17** |
| all four rankings, Metric-AI | 28 / 32 / 34 | 4 / 5 / 5 | 6 / 6 / 6 | 14 / 15 / 17 |

No single way of searching wins everywhere. The meaning of the question works badly for Latin letters. Gemma's Armenian search words repair that but do worse on the physics chat. The mix does well on all four groups, which is why I use it.

The answers were tested on a made-up class chat in Armenian with 18 posts, no titles, small talk, replies, Latin letters and a PDF. The bot kept or dropped all 15 clear messages correctly, answered 15 of 16 questions and refused all 4 that the chat didn't cover, at about 4.2 seconds per question with two at a time. Some of its answers:

| Question | Answer of the bot | From |
|---|---|---|
| Կարո՞ղ եմ քննությանը գիրք բացել (Can I open a book in the exam?) | Ոչ, քննությունը գրավոր է և նյութերից օգտվել չի կարելի (No, the exam is written and no materials are allowed) | a message |
| Ո՞ր ալգորիթմն է գտնում ամենակարճ ճանապարհը, երբ ճանապարհները տարբեր երկարություն ունեն (Which algorithm finds the shortest path when the roads have different lengths?) | Երբ ճանապարհները տարբեր երկարություն ունեն (կշռված գրաֆներ), օգտագործվում է Դեյկստրայի ալգորիթմը, եթե կշիռները բացասական չեն (Dijkstra's algorithm, if no weight is negative) | the PDF |
| What is dynamic programming good for? | Dynamic programming stores the answers to subproblems in a table so that the same calculation is not performed twice. | a message in Armenian |
| Ի՞նչ է նեյրոնային ցանցը (What is a neural network?) | refused | – |

The second question never says "weighted graph", and the third is in another language than the note.

The one wrong case was "When is the midterm and where?" in English. The two right messages were first and second, but Gemma wrote that the notes "only mention a class on November 14 in hall 305" and refused. It had read the reply and didn't connect it with the midterm. The same question in Armenian and in Latin letters worked.

The physics notes show another weakness. "Why is charge conserved?" finds the right chapter, but the answer only says that an equation there "expresses the law of conservation of charge". The place is right and the "why" is missing.

Embedding all 1,273 pieces takes 7 seconds. A picture is usually read in 2 to 4 seconds, and one that can't be read takes about 25.

These numbers have limits. The questions were written for this test and there are few of them, so a difference of one or two is chance. When the test was repeated, the lines that depend on Gemma's search words changed by up to three and the mix by one. On the articles the right piece reached the model for 47 of 48 questions each time. The mix was also chosen on the same questions that are reported here, and Wikipedia articles are cleaner than real notes.

## 5. What I tried and dropped

Some ideas looked good and didn't survive testing. Three of them are described above: searching by words alone, the 60-character minimum and the 30-minute pause. The others were:

- A separate ranking for each language. English words matched noise in formulas, and one combined list of words did better.
- Putting wrong readings of handwriting into the search. An invented formula is worse than a gap.
- Giving the description of one photo as context for the next. The descriptions began to copy each other.
- The usual fusion constant of 60 [10]. With 10 the results were slightly better on both sets.
- Letting Gemma repair its Armenian quiz questions. Even when it was told exactly which words don't exist, 26 of 38 were still there afterwards. Dropping the question works better.
- Writing the quiz in English first and then translating it. Some terms got better and others became words that don't exist.

I also left some things for later. A reranker would probably help, since Anthropic reports 67% fewer failed searches with one [1], but it is a third model on the same card. A knowledge graph would take too much work per post for chats of this size. Voice messages and a better reader for handwriting are missing as well.

## 6. What it can't do yet

Armenian answers still contain misspelled and sometimes invented words. In the runs above the bot wrote "անփոխին" instead of "անփոփոխ" (unchanged) and "առաջադիրն" instead of "առաջադրանքն" (the task). The facts should be checked against the originals. Handwriting can be found only through its chapter and a rough description, not through its own text.

Part of the problem comes from reading the photos. "Poynting" became "Դյուզենտիգի", and the quiz copied it. So the quiz now shows Gemma the photos themselves instead of the text read from them, and terms like "Պոյնտինգի վեկտոր" and "բևեռացում" came out right. The dictionary drops the rest of the invented words, but it can't notice a real word in the wrong place, like "ճաշի" (of the lunch) instead of "դաշտի" (of the field). Its explanations and the normal answers are not checked with the dictionary.

Telegram sets some limits too. A bot sees nothing from before it joined, so older posts need an export and `scripts/import_chat.py`. It can't download files over 20 MB. Unread posts are kept for 24 hours, so the bot misses some if my PC is off for longer.

Everyone who adds the bot uses my graphics card and my disk, and there is no limit yet on how many chats one person can add.

## 7. Sources

1. Anthropic: [Introducing Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval), 2024
2. Chan et al.: [Don't Do RAG: When Cache-Augmented Generation is All You Need for Knowledge Tasks](https://arxiv.org/abs/2412.15605), 2024
3. Liu et al.: [Lost in the Middle: How Language Models Use Long Contexts](https://arxiv.org/abs/2307.03172), 2023
4. Karpukhin et al.: [Dense Passage Retrieval for Open-Domain Question Answering](https://arxiv.org/abs/2004.04906), 2020
5. Navasardyan et al.: [Less is More: Adapting Text Embeddings for Low-Resource Languages with Small Scale Noisy Synthetic Data](https://arxiv.org/abs/2603.22290), 2026
6. Metric-AI: [ArmBench-TextEmbed](https://huggingface.co/spaces/Metric-AI/ArmBench-TextEmbed), results file read on 30 December 2026
7. Yu et al.: [Arctic-Embed 2.0: Multilingual Retrieval Without Compromise](https://arxiv.org/abs/2412.04506), 2024
8. Sarthi et al.: [RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval](https://arxiv.org/abs/2401.18059), 2024
9. Faysse et al.: [ColPali: Efficient Document Retrieval with Vision Language Models](https://arxiv.org/abs/2407.01449), 2024
10. Cormack, Clarke, Buettcher: [Reciprocal rank fusion outperforms Condorcet and individual rank learning methods](https://doi.org/10.1145/1571941.1572114), SIGIR 2009
11. Google: [Generate Flashcards or Quizzes](https://support.google.com/notebooklm/answer/16958963?hl=en), help page read on 30 December 2026
12. Noorbakhsh et al.: [Savaal: Scalable Concept-Driven Question Generation to Enhance Human Learning](https://arxiv.org/abs/2502.12477), 2025
13. Wei, Stamper, Carvalho: [Generate-Then-Validate: A Novel Question Generation Approach Using Small Language Models](https://arxiv.org/abs/2512.10110), LAK 2026
14. [dictionary-hy](https://github.com/wooorm/dictionaries/tree/main/dictionaries/hy), Armenian spelling dictionary from the araktransfer project

The test articles are from Armenian Wikipedia (CC BY-SA). The code and the text of this report were drafted with an AI coding assistant.
