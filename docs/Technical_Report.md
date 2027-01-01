# Technical Report

Retrieval-augmented question answering and quiz generation over a class chat

Grigor Grigoryan · Natural Language Processing · 30 December 2026

[*Ask Your Class Chat*](Class_Chat_Bot_Report.pdf) explains what the bot does and the ideas behind it. This report covers the engineering: which models were chosen and on what evidence, how retrieval works, which hyperparameters are set, and what was measured. The retrieval experiments can be repeated with the scripts in `evaluation/` (section 10).

## 1. The system

![The ingestion pipeline and the query pipeline](img/pipeline.svg)

Three processes run on one PC. `bot.py` handles Telegram, storage and retrieval. Two llama.cpp servers (build 13805) run the models behind OpenAI-compatible HTTP endpoints, so either model can be replaced in `.env`.

| | Language model | Vision encoder | Embedding model |
|---|---|---|---|
| Model | Gemma 4 12B, QAT | part of Gemma (mmproj) | Snowflake Arctic Embed L v2.0 |
| File | Q4_0, 6.98 GB | 175 MB | f16, 1.16 GB |
| Context | 2 × 16,384 tokens | 1,120 tokens per image | 4 × 2,048 tokens |
| Task | classification, OCR, query expansion, generation | images and scans | chunk and query embeddings |

Everything runs on an RTX 5070 Ti with 16 GB. About 12.9 GB of VRAM are in use, the desktop included, so a third model of a useful size doesn't fit.

The notes are kept in one SQLite file. `posts` has one row for each message, `chunks` its extracted text, `topics` and `post_topics` its topic labels, and `vectors` the embeddings. The key of an embedding is the SHA-1 hash of the model name and the exact input text. When a title changes, only the chunks below it are embedded again, and embeddings of two different models are never mixed.

## 2. Ingestion

### 2.1 Message classification and OCR

Gemma classifies new messages in batches of up to 15 and sees the four messages before them. The classes are title, note and chatter. A message without a predicted class is kept.

Images are transcribed with at most 2,000 output tokens. A transcription is rejected when a third of its words are marked as unclear, or when the output degenerates into repetition. Repetition is detected with the share of distinct word trigrams: the output counts as a loop when it has at least 40 trigrams and fewer than 40% of them are distinct. In a real loop the share was 3%, and in 100 readable images never below 78%.

### 2.2 Chunking

The text is split into chunks of at most 900 characters, at line or sentence boundaries. The heading of a file page is repeated in each of its chunks. Before a chunk is indexed, code prepends a context header:

- the chapter title and the file name
- for a reply, up to 200 characters of the message it answers
- for any other text under 150 characters, the last 200 characters before it

This is contextual retrieval [1]. Anthropic generates the header with an LLM; here it comes from Telegram metadata and costs nothing. Both choices were measured with the retrieval of section 4. Hit@k is the number of questions with a relevant chunk among the top k.

| Chunks, 65 questions | Hit@1 | Hit@3 | Hit@8 |
|---|---|---|---|
| **with context header (used)** | **54** | **61** | **64** |
| without context header | 51 | 60 | 63 |

| Chunk size, 48 questions | Chunks | Hit@1 | Hit@3 | Hit in the top 7,200 characters |
|---|---|---|---|---|
| 450 characters | 2,775 | 39 | 46 | 48 |
| **900 characters (used)** | **1,273** | **39** | **45** | **47** |
| 1,800 characters | 637 | 37 | 47 | 47 |

The context header helps a little. The chunk size hardly matters: 450 characters would have been just as good, but would double the number of chunks to store and embed.

## 3. Choosing the embedding model

Dense retrieval needs an embedding model that works within Armenian and across languages, because an English or Russian question must find an Armenian chunk. It has to fit into VRAM next to Gemma and run in llama.cpp.

### 3.1 The candidates

ArmBench-TextEmbed [2, 3] is a public benchmark for Armenian text embeddings. Its retrieval metric is top-20 accuracy: the share of queries with the relevant passage among the first 20 results.

| Model | Top-20 acc. | Parameters | Max. input | License | Tested |
|---|---|---|---|---|---|
| **Snowflake Arctic Embed L v2.0** [4] | **0.92** | 568 million | 8,192 tokens | Apache 2.0 | yes |
| Metric-AI armenian-text-embeddings-2-large [2] | 0.88 | 560 million | 512 tokens | MIT | yes |
| Qwen3-Embedding-4B | 0.68 | 4 billion | 32,000 tokens | Apache 2.0 | no |
| Qwen3-Embedding-0.6B | 0.52 | 596 million | 32,000 tokens | Apache 2.0 | no |
| EmbeddingGemma 300M | 0.03 | 303 million | 2,048 tokens | Gemma | no |

The number of parameters is no guide: with 4 billion, Qwen3 comes only third. The spread is so large that the model has to be selected on Armenian data. The benchmark is run by Metric-AI, the makers of the second model, and still puts another model first.

### 3.2 Evaluation on my own data

A benchmark says little about OCR text from a Russian book under Armenian titles, so the two best models were compared on two corpora. The first consists of 43 Armenian Wikipedia articles as one chat without titles, with 48 questions: 36 in Armenian, 6 in romanized Armenian (Latin script), and 6 in English or Russian. The second is a real physics chat with 17 questions. For the articles, a chunk is relevant if it comes from the right article and, for many questions, contains the answer. For the physics chat it must come from the right chapter.

Each cell shows Hit@1 / Hit@3 / Hit@8.

| Ranking | Questions | Snowflake | Metric-AI |
|---|---|---|---|
| question embedding | Armenian (36) | 27 / 33 / 36 | 25 / 31 / 34 |
| | romanized (6) | 1 / 2 / 3 | 2 / 3 / 3 |
| | English, Russian (6) | 6 / 6 / 6 | 6 / 6 / 6 |
| | physics chat (17) | 12 / 15 / 15 | 11 / 13 / 15 |
| | **all (65)** | **46 / 56 / 60** | **44 / 53 / 58** |
| embedding of the Armenian expansion | all (65) | 46 / 55 / 62 | 48 / 57 / 63 |
| full hybrid retrieval (section 4) | all (65) | 53 / 60 / 64 | 52 / 58 / 62 |

The differences are at most 3 of 65 questions and don't all point the same way. This sample is too small to rank the two models. It only shows that both are good enough.

Both models are weak on romanized Armenian, where the question embedding reaches Hit@8 in only 3 of 6 cases. That is why the query is also expanded with Armenian terms, and the expansion is embedded separately.

### 3.3 The decision

With equal retrieval quality, practical reasons decided for Snowflake:

- **Input length.** It accepts 8,192 tokens. Some Armenian chunks exceed the 512 tokens of the other model and had to be truncated.
- **Format.** A GGUF file exists. The Metric-AI model had to be converted first.
- **Precision.** At 1.16 GB it fits in half precision (f16), so no quantization was needed.

The inference settings have to match the training. Snowflake uses CLS pooling, with the prefix `query: ` for queries and none for passages. The Metric-AI model uses mean pooling, with the prefixes `query: ` and `passage: `. A wrong setting causes no error message, so it is easy to miss.

Embedding all 1,273 chunks takes 7 seconds. The embeddings have 1,024 dimensions and are L2-normalized, so cosine similarity is a dot product.

## 4. Retrieval

### 4.1 Query expansion

Gemma expands the question with search terms in Armenian, English and Russian, up to 160 characters in the last two, and selects up to three topics from the topic list. If its output degenerates into repetition, retrieval continues with the original question alone.

### 4.2 Four rankings

**Sparse: BM25.** The question and all expansion terms are scored with BM25 (k1 = 1.5, b = 0.75). The index contains words and, for words longer than four letters, their character 4-grams. This handles Armenian inflection without a stemmer: "տերևները" and "տերևներին" are different words, but share the 4-grams `#տերև`, `#երևն`, `#րևնե` and `#ևներ`. The # marks a 4-gram.

```
BM25(q, d) = Σ t∈q   IDF(t) · tf · (k1 + 1) / (tf + k1 · (1 − b + b · |d| / avgdl))
IDF(t)     = ln(1 + (N − n + 0.5) / (n + 0.5))

tf: frequency of t in d    N: number of chunks    n: chunks that contain t
|d|: length of d           avgdl: mean length
```

**Dense: question embedding.** Chunks are ranked by the cosine similarity between their embedding and the embedding of the question.

**Dense: expansion embedding.** The same, with the embedding of the Armenian expansion terms.

**Topics.** The six best chunks of each selected topic, one topic after another, form the fourth ranking.

### 4.3 Reciprocal rank fusion

BM25 scores and cosine similarities have different scales and can't be added. Reciprocal rank fusion (RRF) [5] only uses the rank r of a chunk in each ranking, counted from 0 and cut off at 50:

```
RRF(d) = Σ over rankings   1 / (k + r(d)),   k = 10
```

For the question "erb a mijankyaly?" (when is the midterm?), three rankings put the message with the question first and its reply second. They get 3 · 1/10 = 0.300 and 3 · 1/11 = 0.273. A page that only the wrong topic puts first gets 1/10 = 0.100. So one wrong ranking loses against three that agree near the top.

### 4.4 Ablation study

One ranking was removed at a time, with the same query expansions for all variants. They were generated again for this test, so the first line differs by one from section 3.2.

| Variant, 65 questions | Hit@1 | Hit@3 | Hit@8 |
|---|---|---|---|
| **all four rankings (used)** | **54** | **61** | **64** |
| without BM25 | 49 | 62 | 65 |
| without the question embedding | 53 | 59 | 64 |
| without the expansion embedding | 54 | 58 | 62 |
| without topics | 53 | 60 | 63 |
| BM25 only | 41 | 51 | 58 |
| both embeddings only | 48 | 60 | 63 |

The largest gain comes from adding dense to sparse retrieval. After that, no ranking is decisive. BM25 is the most interesting case: without it, Hit@8 is complete, but Hit@1 drops from 54 to 49. So it improves precision at the top and not recall. The topics help only in the physics chat, where titles exist.

| RRF constant k | 1 | 5 | **10** | 20 | 60 |
|---|---|---|---|---|---|
| Hit@1 | 53 | 55 | **54** | 54 | 51 |
| Hit@8 | 64 | 63 | **64** | 64 | 63 |

The usual value is 60. With only four rankings, a smaller k, which gives more weight to the top ranks, did slightly better. Between 1 and 20 it makes no real difference.

### 4.5 Context expansion

The top 8 chunks always go into the prompt. The rest of the budget of 12,000 characters is filled with neighbouring chunks, in the order of this priority, smallest first:

```
priority = distance in chunks + rank of the hit / 2
```

The message that a reply answers has the distance 0.5. Only chunks of the same chapter count, and none that is more than 24 away. So the neighbourhood of the best hits grows first, and a short chapter is included completely. In an earlier version, whole chapters were added hit by hit, and long irrelevant chapters pushed the relevant chunk out.

### 4.6 Exact nearest-neighbour search

FAISS is mostly used for approximate nearest-neighbour search. Here, one matrix-vector product in numpy compares the query with every chunk, so the search is exact:

| Chunks | 1,273 | 10,000 | 100,000 | 300,000 |
|---|---|---|---|---|
| Latency | 0.1 ms | 0.5 ms | 9 ms | 28 ms |
| Memory | 5 MB | 41 MB | 410 MB | 1.2 GB |

The two real chats collected so far have 340 chunks together. The first bottleneck would be somewhere else: the in-memory index is rebuilt after every new post, which takes 30 ms for 340 chunks and grows linearly. At 100,000 chunks that would be about 9 seconds, so incremental indexing would be needed long before an approximate index.

## 5. Answer generation

### 5.1 Prompt budget

The context window of one request has 16,384 tokens. Gemma's tokenizer is inefficient for Armenian, with about 1.8 characters per token.

| Part | Limit | Tokens, about |
|---|---|---|
| retrieved chunks | 12,000 characters | 6,700 |
| two original images | 1,120 tokens each | 2,200 |
| topic list | 3,000 characters | 1,700 |
| generated answer | 900 tokens | 900 |

Together this is about 11,500 tokens in the worst case, which leaves room for the instructions and the question.

### 5.2 Constrained decoding

The output is constrained by a JSON schema: at each step, the server allows only tokens that keep the output valid. Three details of the schema turned out to matter:

- **Field order.** Generation is autoregressive, so `excerpts` comes first, then `answer`, and `found` last. The decision can then depend on the evidence.
- **Script.** Gemma sometimes mixes scripts inside a word, for example "դասifikացում". For Armenian text the schema has a regular expression that allows only words written fully in Armenian or fully in Latin script.
- **Maximum length.** Without one, a list of search terms can degenerate into repetition until the token limit.

Decoding is greedy (temperature 0). If the output is truncated or is not valid JSON, the request is repeated once with temperature 0.2. At the end, code verifies that the cited excerpts were really in the prompt. If not, the bot says that the notes don't answer the question and shows the closest places.

### 5.3 Language identification

The script of the message is checked first. Armenian or Cyrillic script determines the language, and a pure formula gets the language the person chose at `/start`. Only Latin script is ambiguous, because it can be English or romanized Armenian ("inch e"), so the model classifies it. In tests with the real model, 33 of 33 questions and 34 of 35 messages during a quiz got the right language.

### 5.4 End-to-end evaluation

The test set is a synthetic class chat in Armenian: 18 posts with small talk, replies, romanized Armenian and a PDF. The bot classified all 15 unambiguous messages correctly, answered 15 of 16 answerable questions and refused all 4 unanswerable ones. The latency is 4.2 seconds per question with two parallel requests.

### 5.5 Access control and originals

For every question the bot asks Telegram whether the person is in each chat at that moment. Telegram guarantees this answer only when the bot is an administrator of the chat. If Telegram says that the person is not in the chat, access is refused. During a quiz the bot asks again before every question.

The button for the originals first sent the saved files again. Now Telegram copies the posts themselves, which keeps albums together and uploads nothing: six posts took 0.2 seconds, against 1.3 seconds before. The saved files are still used for deleted posts, for chats that forbid copying and for imported posts.

Each cited source is also a link that opens the message in its chat. Telegram has such links only in channels and supergroups. In a small group the answer gives the chat, the chapter and the time instead.

### 5.6 Error reports

The tests above use questions that I wrote myself. To collect real failures, a person can report an answer or a quiz question with one button and say what is wrong. The report stores the question, the query expansion, the retrieved chunks with their scores, the raw model output and the answer shown. It is a file on the server, without the name or ID of the person. So it can be seen afterwards whether retrieval missed the right chunk or the model misread it. Answers are only kept in memory until somebody reports one.

## 6. Quiz generation

```
for each topic, in random order, until there are enough questions:
    take up to 3,500 characters of neighbouring chunks, at most 3 images
    generate 2 questions with 4 options each                            temperature 0.4
    filter each question:
        format               4 distinct options, at most 100 characters each,
                             the correct one not much longer than the distractors
        spelling             at most (attempt − 1) out-of-vocabulary Armenian words
        self-verification    answered twice without the key,
                             options shuffled                           temperature 0
    after 3 failed attempts in a row, skip the topic
```

The length rule prevents a common flaw: models tend to explain the correct option, and then the longest option is always the right one. The two verification runs use different option orders, which exposes position bias. In two tests, 9 of 16 and 16 of 28 questions passed self-verification.

### 6.1 Spelling check

The check uses a Hunspell dictionary with 68,000 Armenian stems and affix rules [6]. A word is analysed by suffix stripping: remove up to three suffixes and test whether the remaining stem is known and allows them. The dictionary lacks many loanwords, and the first version of the check also rejected correct words like "սկալյար" (scalar). So 1,350 prefixes of words were added that appear in at least two Wikipedia articles, because a misspelling rarely appears twice, and 31 textbook words by hand. Of 163 out-of-vocabulary (OOV) words that Gemma wrote in earlier tests, this list accepts only eight more than the first version, so it hardly weakens the check.

### 6.2 Repairing rejected questions

Two approaches were tested, and both failed:

- **Re-prompting with the OOV words.** The questions had 38 OOV words before and 26 afterwards, and 23 of those were the same words.
- **Back-translating the OOV words.** Gemma can't recover the intended meaning of a hallucinated word. "միջամպաշակը" stood for the interval between two events, and it translated it once as "intermediate states" and once as "intermediate stage".

A third approach worked: generate the question in English from the source pages and translate it as a whole with Google Translate. In 14 sentences with 79 longer words, none was hallucinated. Five were OOV, all of them real words such as "ինվարիանտ". But Google needs a key and gets to see the question, so open models were tested next.

### 6.3 Open machine translation models

| Candidate | License | English to Armenian |
|---|---|---|
| **Hy-MT3**, Tencent, November 2026 [13] | Apache 2.0 | one of 102 supported languages, official GGUF files |
| TranslateGemma, Google, January 2026 [14] | Gemma | trained with extra synthetic data for this pair |
| NLLB-200, Meta, 2022 [15] | non-commercial | supported, chrF 57.8 for the largest model (54B) |
| MADLAD-400, Google, 2023 [16] | Apache 2.0 | supported, chrF 47.2 for the small model (3B) |

The scores for the last two are from the MADLAD paper. None was found for Armenian with the two new ones, so Hy-MT3 was tested here, because it needs no login and runs in llama.cpp. Each model translated the same 14 sentences and 12 quiz questions about physics. An OOV word is not always wrong, because the dictionary lacks real loanwords, so the output was also inspected by hand. Gemma runs unconstrained here, without the script pattern of section 5.2.

| Model, on the GPU | OOV, sentences | OOV, quiz | chrF vs. Google | Latency |
|---|---|---|---|---|
| Gemma 4 12B | 10 of 80 | 28 of 277 | 61 | 2.0 s |
| Hy-MT3 1.8B | 8 of 82 | 15 of 269 | 64 | 0.8 s |
| **Hy-MT3 7B** | **4 of 78** | **7 of 264** | **72** | **3.9 s** |
| Hy-MT3 7B with a domain hint | 4 of 77 | 7 of 263 | 73 | 3.8 s |

The OOV count misses a second type of error. Gemma hallucinates words. The 1.8B model rarely does, but it uses wrong ones: "proper time" became "պատշաճ" (decent) time, and "quadratic" became "երկրորդական" (secondary). A dictionary can't detect such mistranslations. The 7B model had almost all terms right. It called "proper time" "իրական" (real) time, where the notes say "սեփական", and the wings in Lebedev's experiment became "necks".

The first of these can be prevented with terminology constraints. Hy-MT3 accepts a glossary in the prompt, and the chapter titles of the notes can serve as one. With "proper time translates to սեփական ժամանակ" it used the right term.

The cost is VRAM. The 7B model needs 5.7 GB, and next to Gemma only 3.2 GB are free. On the CPU alone it generates 8 tokens per second, so a question takes about 41 seconds instead of 3. That would be acceptable for the few questions that fail three times, but not for every question.

The bot doesn't use this model. It would only repair Armenian that Gemma can't write, at the price of a third model and a slow step. A model that writes good Armenian itself would solve the problem where it starts, so that is tried first (section 7). The test stays here as a measure for it.

## 7. Next step: a language model made for Armenian

Gemma's Armenian is the weakest part of the bot. ArmBench-LLM [7] compares language models on Armenian tasks. The table shows BLEU for the translation of short sentences, Belebele for reading comprehension, and the Armenian version of MMLU-Pro for subject knowledge.

| Model | Translation (BLEU) | Belebele | MMLU-Pro-Hy |
|---|---|---|---|
| **Ayb 9B**, made for Armenian [8] | **31.9** | **0.96** | 0.48 |
| Ayb 4B | 26.1 | 0.86 | 0.41 |
| Gemma 4 31B | 28.4 | 0.78 | **0.79** |
| Gemma 3 12B | 3.8 | 0.62 | 0.51 |
| Qwen3.5 9B | 0.3 | 0.44 | 0.19 |

Gemma 4 12B, the model used here, is not in this list, and Ayb comes from the group that runs the benchmark. So the table was a reason to test Ayb, but didn't show that it is better for this bot.

### 7.1 The model and its conversion

Ayb 9B is built on Qwen3.5 9B, with an extended Armenian tokenizer and continued pretraining on Armenian text. It keeps the vision encoder. The license allows only non-commercial use. Its makers approve every user by hand, and I got access on 30 December 2026.

There was no GGUF file, so I converted the model with llama.cpp to 8 bits per weight (Q8_0, 9.5 GB). The converted model repeats two examples of the model card almost word for word. It fits only in the place of Gemma, not next to it.

The new tokenizer caused one problem. Its 2,547 Armenian tokens are stored as added tokens. The original tokenizer goes through the text from left to right and takes the longest one that fits. llama.cpp looks for the longest token in the whole text first, then for the next one. In 30,000 characters of physics articles, 13% of the tokens differ. To see whether this matters, the model had to predict the next token at 100 places from the 150 tokens before it:

| Tokens split by | Next token right | Mean log probability |
|---|---|---|
| the original tokenizer | 76 of 100 | −1.14 |
| llama.cpp | 74 of 100 | −1.18 |

The loss is small, so the bot would use llama.cpp as it is.

### 7.2 Comparison with Gemma

Both models did the same work with the same prompts, one run each.

| Test | Gemma 4 12B | Ayb 9B |
|---|---|---|
| Quiz: questions with two or more OOV words, unfiltered | 10 of 20 | **3 of 20** |
| Quiz: OOV words | 30 of 477 | **10 of 507** |
| Quiz: time per question | 19 s | **9 s** |
| Sentences translated into Armenian (section 6.3), chrF vs. Google | 61 | **80** |
| Lesson plan of Gemma, translated: OOV words | 25 of 558 | **19 of 554** |
| Lesson plan of Gemma, translated: texts left in English | **4 of 60** | 11 of 60 |
| Synthetic class chat (section 5.4) | **15 of 16 answered, 4 of 4 refused** | 14 of 16 answered, 3 of 4 refused |
| Lesson plan written alone | complete | no recap, title page used as the teacher's text |
| Photos of Armenian pages | **readable** | unusable |
| Characters per token in Armenian | 1.9 | **3.1** |

**Armenian.** Ayb writes real words. Almost all of the 19 OOV words in its translation are loanwords and regular compounds that the dictionary lacks, such as "կոնվոլյուցիոն". Gemma's 25 include invented ones such as "փխրանցերեն", and it also changes the meaning: "edges" became "կքառակուսիներ", and "we unfreeze the backbone" became "we don't freeze" it. Ayb translated both correctly. It still makes mistakes with terms: "interval" became "ընդմիջում" (a break), and Brewster became "Բրյուեր".

**Photos.** Ayb read a Russian page and a page of formulas mostly right. From one Armenian page it made meaningless letters, and on another it repeated one sentence until the token limit. In a first quiz run it got the photos itself. Only 1 of 20 questions had two or more OOV words there, but it can't have read the Armenian pages. So in the run above it got the text that Gemma had read from the photos. Seven of its ten OOV words are wrong, and some of them are misread words that it copied.

**Instructions.** In the class chat, Ayb answered two English questions in Armenian, and it gave the date of the midterm for the final project. Asked to translate 12 quiz questions, it answered them instead. In long lists of texts it leaves some in English. Translating them one by one may help, which is not tested yet.

The numbers count words, not the quality of the questions. Some questions of both models are correct Armenian but ask nothing useful. That has to be judged by a reader.

So Ayb can't replace Gemma, but the two complete each other:

| Task | Model |
|---|---|
| Read photos, sort posts, find topics | Gemma |
| Write the lesson plan in English, answer in English and Russian | Gemma |
| Answers and quizzes in Armenian, from the text that Gemma read | Ayb |
| Translate the lesson plan into Armenian | Ayb |

Only one of them fits on the GPU at a time. Loading took 5 seconds for Ayb and 8 for Gemma, and everyone in the queue waits for it. llama.cpp can make this change itself: in router mode with `--models-max 1` it loads the model that a request names. The queue should then answer all waiting questions for one model before it changes to the other. This is not built yet; the bot still uses Gemma for everything.

### 7.3 Later: rendering formulas

The prompts ask Gemma for formulas as plain text, like `E = (E' + V/c · H') / sqrt(1 - V²/c²)`, and code converts LaTeX that appears anyway. This is hard to read when a formula has several fractions or indices.

A LaTeX rendering tool is planned for later. In Telegram it may need no pictures: the Bot API now has rich messages that display LaTeX. The library used here (python-telegram-bot 22.8) doesn't support them yet, so they would need a direct API call. The PDF of a lesson plan needs a renderer of its own. Two things have to be tested first: whether Gemma writes valid LaTeX often enough, and what is shown when it doesn't.

## 8. Concurrency and scheduling

The LLM server has two parallel slots, and a semaphore in `llm_backend.py` limits the client to two concurrent requests. Above that, each type of work has its own rule:

| Work | Scheduling |
|---|---|
| Questions about notes | FIFO queue, at most 3 waiting per person |
| Quiz generation | one question at a time, so one slot stays free |
| Lesson plans | at most 3 people at a time, because one plan takes minutes |
| Ingestion | lowest priority, only when no request is waiting |

## 9. Rejected alternatives and threats to validity

| Alternative | Why it was rejected |
|---|---|
| Long-context prompting [1, 9] | Works for one small chat, but not for several, and models use the middle of a long prompt less well [10] |
| Hierarchical summaries, RAPTOR [11] | Have to be updated after new posts; a topic list answers the same questions |
| Image embeddings, ColPali [12] | Need another model in VRAM |
| A JEPA model for handwriting and image embeddings [17, 18] | JEPA predicts embeddings, not text, so a page still has to be transcribed by another model. In a comparison of pretraining methods for handwriting on six benchmarks, it had more character errors than pixel reconstruction on each of them. VL-JEPA can search images by text, but its paper reports no results for reading text |
| One BM25 ranking per language | English terms matched noise in formulas; one combined query did better in a small trial |
| Indexing failed transcriptions | A hallucinated formula from handwriting is worse than a gap |
| Earlier image captions as context | The captions began to copy each other |
| English quiz, translated by Gemma | Some terms got better, others became hallucinated words |
| Reranker | Would probably help: Anthropic reports 67% fewer failed retrievals with one and 49% without it [1]. But it is also another model |

The test set is small: 65 questions, written for these experiments, so a difference of one or two is within noise. There is no held-out set. The hyperparameters were tuned on the same questions that are reported here, so the results on new questions will be somewhat lower. Wikipedia articles are cleaner than real notes, and the physics chat is a single example. When the comparison was repeated, rankings that depend on the query expansion changed by up to three questions and the full hybrid retrieval by one.

## 10. Reproducibility

Both model servers have to be running, and `fetch_articles.py` has to run first.

| Command | Result |
|---|---|
| `python evaluation/fetch_articles.py` | the Wikipedia articles |
| `python evaluation/compare_search.py` | section 3.2, with the second embedding model started by `start_embeddings.ps1 -Model <file> -Pooling mean -Port 8082` |
| `python evaluation/ablation.py ranks` | section 4.4 |
| `python evaluation/ablation.py context` and `size` | section 2.2 |
| `python evaluation/ablation.py speed` | section 4.6 |
| `python evaluation/class_chat.py` | section 5.4 |
| `python evaluation/translation.py 8084` | section 6.3, for a model on this port |
| `python -m pytest` | 170 automatic tests with a simulated Telegram |

The physics chat is private and not in the repository, so its rows are left out when the scripts run elsewhere. The numbers in sections 5.3 and 5.5, those of section 6 before 6.3, most of section 7, and the repetition threshold in section 2.1 come from single trials, and their scripts are not in the repository.

## Sources

1. Anthropic: [Introducing Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval), 2024
2. Navasardyan et al.: [Less is More: Adapting Text Embeddings for Low-Resource Languages with Small Scale Noisy Synthetic Data](https://arxiv.org/abs/2603.22290), 2026
3. Metric-AI: [ArmBench-TextEmbed](https://huggingface.co/spaces/Metric-AI/ArmBench-TextEmbed), read on 30 December 2026
4. Yu et al.: [Arctic-Embed 2.0: Multilingual Retrieval Without Compromise](https://arxiv.org/abs/2412.04506), 2024
5. Cormack, Clarke, Buettcher: [Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods](https://doi.org/10.1145/1571941.1572114), SIGIR 2009
6. [dictionary-hy](https://github.com/wooorm/dictionaries/tree/main/dictionaries/hy), Armenian spelling dictionary from the araktransfer project
7. Metric-AI: [ArmBench-LLM](https://huggingface.co/spaces/Metric-AI/ArmBench-LLM), read on 30 December 2026
8. Metric-AI: [Ayb: Language models for Armenian](https://huggingface.co/blog/Metric-AI/ayb-05-intro), 2026
9. Chan et al.: [Don't Do RAG: When Cache-Augmented Generation is All You Need for Knowledge Tasks](https://arxiv.org/abs/2412.15605), 2024
10. Liu et al.: [Lost in the Middle: How Language Models Use Long Contexts](https://arxiv.org/abs/2307.03172), 2023
11. Sarthi et al.: [RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval](https://arxiv.org/abs/2401.18059), 2024
12. Faysse et al.: [ColPali: Efficient Document Retrieval with Vision Language Models](https://arxiv.org/abs/2407.01449), 2024
13. Tencent Hunyuan: [Hy-MT3: More Accurate, Robust and Practical Multilingual Translation Models in the Wild](https://arxiv.org/abs/2611.27673), 2026
14. Google Translate Research: [TranslateGemma Technical Report](https://arxiv.org/abs/2601.09012), 2026
15. Meta: [NLLB-200](https://huggingface.co/facebook/nllb-200-3.3B), 2022
16. Kudugunta et al.: [MADLAD-400: A Multilingual And Document-Level Large Audited Dataset](https://arxiv.org/abs/2309.04662), 2023
17. [Handwritten Text Recognition Lives in the High-Pixel Variance Subspace](https://arxiv.org/abs/2609.35473), NeurIPS 2026
18. [VL-JEPA: Joint Embedding Predictive Architecture for Vision-language](https://arxiv.org/abs/2512.10942), ICLR 2026

The test articles are from Armenian Wikipedia (CC BY-SA). The code and the text of this report were drafted with an AI coding assistant.
