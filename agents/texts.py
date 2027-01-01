"""The bot's own messages for students, in the three languages a person can choose at /start.

What the model writes is not here: prompts.py tells it which language to use. The dialogue about
lesson plans, /status and the reasons why a file could not be read are only in English for now.
"""

LANGUAGES = {"hy": "Armenian", "en": "English", "ru": "Russian"}  # the names the prompts use
BUTTONS = [("Հայերեն", "hy"), ("English", "en"), ("Русский", "ru")]
ASK_LANGUAGE = "🌐 Ընտրիր լեզուն\n🌐 Choose your language\n🌐 Выбери язык"

TEXTS = {
    # ------------------------------------------------------------ start
    "start": {
        "en": """👋 I turn lecture slides into a ready lesson plan.

I also answer questions from the notes in your chats: add me to a chat, then write me a question. /chats shows the chats. /quiz tests you on the notes.

<b>How a lesson plan works</b>
1. Send me your slides as PDF or PPTX.
2. Send /plan and answer four short questions.
3. Read the preview. I send the email only after you approve it.

<b>Example</b>
<code>/plan 45 | 3rd-year students | English | name@example.com</code>
gives a 45-minute plan with objectives, timing, exercises with answers, and checked links.

/help shows all commands.""",
        "hy": """👋 Ես դասախոսության սլայդներից պատրաստում եմ դասի պլան։

Նաև պատասխանում եմ հարցերի քո չաթերի նշումներից. ավելացրու ինձ չաթում, հետո գրիր ինձ հարցդ։ /chats ցույց է տալիս չաթերը։ /quiz ստուգում է գիտելիքներդ այդ նշումներով։

<b>Ինչպես է ստացվում դասի պլանը</b>
1. Ուղարկիր սլայդները՝ PDF կամ PPTX։
2. Ուղարկիր /plan և պատասխանիր չորս կարճ հարցի։
3. Կարդա նախնական տարբերակը։ Նամակն ուղարկում եմ միայն քո հաստատումից հետո։

<b>Օրինակ</b>
<code>/plan 45 | 3rd-year students | Armenian | name@example.com</code>
Կստանաս 45 րոպեի պլան՝ նպատակներով, ժամանակացույցով, վարժություններով ու պատասխաններով և ստուգված հղումներով։

/help ցույց է տալիս բոլոր հրամանները։""",
        "ru": """👋 Я делаю из слайдов лекции готовый план урока.

Ещё я отвечаю на вопросы по записям из твоих чатов: добавь меня в чат и напиши мне вопрос. /chats показывает чаты. /quiz проверяет знания по этим записям.

<b>Как получается план урока</b>
1. Пришли слайды в PDF или PPTX.
2. Отправь /plan и ответь на четыре коротких вопроса.
3. Прочитай предварительный вариант. Письмо я отправлю только после твоего согласия.

<b>Пример</b>
<code>/plan 45 | 3rd-year students | English | name@example.com</code>
Получится план на 45 минут: цели, время, упражнения с ответами и проверенные ссылки.

/help показывает все команды.""",
    },
    "language": {
        "en": "🌐 I write in English. If you write to me in Armenian or Russian, I answer in that language. /language changes this.",
        "hy": "🌐 Ես գրում եմ հայերեն։ Եթե ինձ գրես անգլերեն կամ ռուսերեն, կպատասխանեմ այդ լեզվով։ Լեզուն փոխելու համար՝ /language",
        "ru": "🌐 Я пишу по-русски. Если напишешь мне по-армянски или по-английски, я отвечу на этом языке. Изменить язык: /language",
    },
    "help": {
        "en": """<b>Commands</b>
/plan – make the lesson package, step by step
/plan <code>minutes | audience | language | email</code> – the same in one line. Language: English, Armenian or both
/research – find web resources for your slides
/research <code>topic</code> – find web resources for any topic
/status – files, current state, last steps and errors
/send – send the approved package
/send <code>email</code> – change the recipient, then approve again
/language – choose Armenian, English or Russian

<b>Your notes</b>
Add me to a chat with notes. Then write me a question here, no command needed.
/chats – the chats we share, each can be switched on or off
/notes – what I have collected and what I am doing now
/quiz – a quiz about your notes: you choose the length, the chats and the topics
/report – say what was wrong

<b>Limits</b>
• PDF or PPTX, up to {megabytes} MB and 200 pages
• In slides I read text and tables, not pictures
• Lessons from {shortest} to {longest} minutes
• A small local model writes the text, so check facts and answers before class
• People I can help with lesson plans at the same time: {people}""",
        "hy": """<b>Հրամաններ</b>
/plan – պատրաստել դասի պլանը քայլ առ քայլ
/plan <code>minutes | audience | language | email</code> – նույնը մեկ տողով։ Լեզուն՝ English, Armenian կամ both
/research – գտնել նյութեր սլայդներիդ համար
/research <code>թեմա</code> – գտնել նյութեր ցանկացած թեմայով
/status – ֆայլը, վիճակը, վերջին քայլերն ու սխալները
/send – ուղարկել հաստատված պլանը
/send <code>email</code> – փոխել ստացողին, հետո նորից հաստատել
/language – ընտրել հայերեն, անգլերեն կամ ռուսերեն

<b>Քո նշումները</b>
Ավելացրու ինձ նշումներով չաթում։ Հետո գրիր հարցդ այստեղ, հրաման պետք չէ։
/chats – մեր ընդհանուր չաթերը, ամեն մեկը կարելի է միացնել կամ անջատել
/notes – ինչ եմ հավաքել և ինչ եմ անում հիմա
/quiz – թեստ նշումներով. ընտրում ես երկարությունը, չաթերն ու թեմաները
/report – գրել, թե ինչն էր սխալ

<b>Սահմանափակումներ</b>
• PDF կամ PPTX՝ մինչև {megabytes} ՄԲ և 200 էջ
• Սլայդներում կարդում եմ տեքստն ու աղյուսակները, ոչ թե նկարները
• Դասը՝ {shortest}-ից {longest} րոպե
• Տեքստը գրում է փոքր մոդել, այնպես որ ստուգիր փաստերն ու պատասխանները
• Դասի պլաններով միաժամանակ օգնում եմ այսքան մարդու՝ {people}
• Դասի պլանի հարցերը առայժմ անգլերեն են""",
        "ru": """<b>Команды</b>
/plan – сделать план урока шаг за шагом
/plan <code>minutes | audience | language | email</code> – то же одной строкой. Язык: English, Armenian или both
/research – найти материалы к слайдам
/research <code>тема</code> – найти материалы по любой теме
/status – файл, состояние, последние шаги и ошибки
/send – отправить одобренный план
/send <code>email</code> – сменить получателя и одобрить снова
/language – выбрать армянский, английский или русский

<b>Твои записи</b>
Добавь меня в чат с записями. Потом напиши вопрос сюда, команда не нужна.
/chats – наши общие чаты, каждый можно включить или выключить
/notes – что я собрал и что делаю сейчас
/quiz – тест по записям: ты выбираешь длину, чаты и темы
/report – написать, что было не так

<b>Ограничения</b>
• PDF или PPTX, до {megabytes} МБ и 200 страниц
• В слайдах я читаю текст и таблицы, но не картинки
• Урок от {shortest} до {longest} минут
• Текст пишет небольшая модель, поэтому проверяй факты и ответы
• С планами уроков я одновременно помогаю стольким людям: {people}
• Вопросы о плане урока пока на английском""",
    },
    # --------------------------------------------------------- problems
    "went_wrong": {
        "en": "❌ Something went wrong. /status shows where we are.",
        "hy": "❌ Ինչ-որ բան սխալ գնաց։ /status ցույց է տալիս վիճակը։",
        "ru": "❌ Что-то пошло не так. /status показывает состояние.",
    },
    "telegram_slow": {
        "en": "❌ Telegram did not answer in time. Please try that again.",
        "hy": "❌ Telegram-ը ժամանակին չպատասխանեց։ Փորձիր նորից։",
        "ru": "❌ Telegram не ответил вовремя. Попробуй ещё раз.",
    },
    "model_problem": {
        "en": "❌ The language model does not answer right now. Please try again in a few minutes.",
        "hy": "❌ Լեզվական մոդելը հիմա չի պատասխանում։ Փորձիր մի քանի րոպեից։",
        "ru": "❌ Языковая модель сейчас не отвечает. Попробуй через несколько минут.",
    },
    "not_understood": {
        "en": "I can't use this. Write me a question, or send slides as PDF or PPTX. /help shows all commands.",
        "hy": "Սա չեմ կարող օգտագործել։ Գրիր հարցդ կամ ուղարկիր սլայդներ՝ PDF կամ PPTX։ /help ցույց է տալիս բոլոր հրամանները։",
        "ru": "С этим я ничего не могу сделать. Напиши вопрос или пришли слайды в PDF или PPTX. /help показывает все команды.",
    },
    # ---------------------------------------------------------- reports
    "report": {"en": "⚠️ Report a mistake", "hy": "⚠️ Հայտնել սխալի մասին", "ru": "⚠️ Сообщить об ошибке"},
    "report_ask": {
        "en": "<b>What is wrong?</b> Describe it in one message. Your question, my answer and the notes I used are saved with it, so that the mistake can be checked and fixed.",
        "hy": "<b>Ի՞նչն է սխալ։</b> Նկարագրիր մեկ հաղորդագրությամբ։ Դրա հետ կպահվեն քո հարցը, իմ պատասխանը և օգտագործված նշումները, որպեսզի սխալը հնարավոր լինի ստուգել և ուղղել։",
        "ru": "<b>Что не так?</b> Опиши одним сообщением. Вместе с ним сохранятся твой вопрос, мой ответ и использованные записи, чтобы ошибку можно было проверить и исправить.",
    },
    "report_ask_general": {
        "en": "<b>What is wrong?</b> Describe it in one message. The last steps of the bot are saved with it, so that the problem can be checked and fixed.",
        "hy": "<b>Ի՞նչն է սխալ։</b> Նկարագրիր մեկ հաղորդագրությամբ։ Դրա հետ կպահվեն բոտի վերջին քայլերը, որպեսզի խնդիրը հնարավոր լինի ստուգել և ուղղել։",
        "ru": "<b>Что не так?</b> Опиши одним сообщением. Вместе с ним сохранятся последние шаги бота, чтобы проблему можно было проверить и исправить.",
    },
    "report_plain": {"en": "Send without a comment", "hy": "Ուղարկել առանց մեկնաբանության", "ru": "Отправить без комментария"},
    "cancel": {"en": "Cancel", "hy": "Չեղարկել", "ru": "Отмена"},
    "report_thanks": {"en": "✅ Thank you. Report {number} is saved.", "hy": "✅ Շնորհակալություն։ Հաղորդում {number}-ը պահված է։", "ru": "✅ Спасибо. Сообщение № {number} сохранено."},
    "report_cancelled": {"en": "Nothing was saved.", "hy": "Ոչինչ չի պահվել։", "ru": "Ничего не сохранено."},
    "report_gone": {
        "en": "You have reported this already, or it is too old. You can still write /report and what was wrong.",
        "hy": "Սա արդեն հայտնել ես, կամ այն շատ հին է։ Կարող ես գրել /report և թե ինչն էր սխալ։",
        "ru": "Об этом уже сообщено, или это слишком старое. Можно написать /report и что было не так.",
    },
    # ------------------------------------------------- chats and their notes
    "notes_off": {"en": "This bot does not collect notes.", "hy": "Այս բոտը նշումներ չի հավաքում։", "ru": "Этот бот не собирает записи."},
    "collect_added": {
        "en": "✅ I now collect notes from <b>{name}</b>.", "hy": "✅ Հիմա նշումներ եմ հավաքում <b>{name}</b> չաթից։", "ru": "✅ Теперь я собираю записи из чата <b>{name}</b>.",
    },
    "collect_shared": {
        "en": "✅ I was added to <b>{name}</b>, where you are too, and collect its notes.",
        "hy": "✅ Ինձ ավելացրել են <b>{name}</b> չաթում, որտեղ դու էլ կաս։ Այնտեղից նշումներ եմ հավաքում։",
        "ru": "✅ Меня добавили в чат <b>{name}</b>, где ты тоже есть. Я собираю записи оттуда.",
    },
    "collect_rules": {
        "en": "I see only new messages.\n\nEveryone in that chat can ask me about it here, as long as they are in it. /chats switches chats on and off for you.",
        "hy": "Տեսնում եմ միայն նոր հաղորդագրությունները։\n\nԱյդ չաթի բոլոր անդամները կարող են ինձ այստեղ հարցեր տալ դրա մասին, քանի դեռ չաթում են։ "
        "/chats հրամանով կարող ես չաթերը միացնել կամ անջատել քեզ համար։",
        "ru": "Я вижу только новые сообщения.\n\nКаждый участник этого чата может задавать мне здесь вопросы о нём, пока он в чате. /chats включает и выключает чаты для тебя.",
    },
    "chats_none": {
        "en": "We share no chats with notes yet. Add me to one, and I collect what is posted there.",
        "hy": "Դեռ ընդհանուր չաթ չունենք։ Ավելացրու ինձ նշումներով չաթում, և ես կհավաքեմ այն, ինչ այնտեղ կգրվի։",
        "ru": "У нас пока нет общих чатов с записями. Добавь меня в такой чат, и я буду собирать то, что там пишут.",
    },
    "chats_head": {
        "en": "<b>Chats with your notes</b>\nPress a chat to switch it on or off for your questions.",
        "hy": "<b>Քո նշումների չաթերը</b>\nՍեղմիր չաթի վրա, որ այն միացնես կամ անջատես քո հարցերի համար։",
        "ru": "<b>Чаты с твоими записями</b>\nНажми на чат, чтобы включить или выключить его для своих вопросов.",
    },
    "chats_foot": {
        "en": "I keep collecting in switched-off chats, so nothing is missing when you switch one on again.",
        "hy": "Անջատված չաթերից էլ եմ շարունակում հավաքել, այնպես որ նորից միացնելիս ոչինչ չի պակասի։",
        "ru": "Из выключенных чатов я тоже собираю записи, поэтому после включения ничего не пропадёт.",
    },
    "kind_picture": {"en": "pictures: {count}", "hy": "նկար՝ {count}", "ru": "картинки: {count}"},
    "kind_file": {"en": "files: {count}", "hy": "ֆայլ՝ {count}", "ru": "файлы: {count}"},
    "kind_text": {"en": "messages: {count}", "hy": "հաղորդագրություն՝ {count}", "ru": "сообщения: {count}"},
    "nothing_yet": {"en": "nothing yet", "hy": "դեռ ոչինչ", "ru": "пока ничего"},
    "last_on": {"en": "last on {date}", "hy": "վերջինը՝ {date}", "ru": "последнее: {date}"},
    "notes_head": {"en": "📚 <b>Your notes</b>", "hy": "📚 <b>Քո նշումները</b>", "ru": "📚 <b>Твои записи</b>"},
    "notes_done": {"en": "✅ I have read everything.", "hy": "✅ Ամեն ինչ կարդացել եմ։", "ru": "✅ Всё прочитано."},
    "notes_reading": {"en": "⏳ I am reading now, {count} left.", "hy": "⏳ Հիմա կարդում եմ, մնաց՝ {count}։", "ru": "⏳ Сейчас читаю, осталось: {count}."},
    "notes_paused": {
        "en": "⏸ {count} waiting, because the language model is off.",
        "hy": "⏸ Սպասում է՝ {count}։ Լեզվական մոդելն անջատված է։",
        "ru": "⏸ Ждут: {count}. Языковая модель выключена.",
    },
    "notes_pictures": {
        "en": "🖼 Pictures or scans that I can't read yet: {count}",
        "hy": "🖼 Նկարներ կամ սքաներ, որոնք դեռ չեմ կարող կարդալ՝ {count}",
        "ru": "🖼 Картинки или сканы, которые я пока не могу прочитать: {count}",
    },
    "notes_count": {
        "en": "{notes} notes from {posts} messages", "hy": "{notes} նշում {posts} հաղորդագրությունից", "ru": "записей: {notes} из {posts} сообщений",
    },
    "notes_last": {"en": "last message: {date}", "hy": "վերջին հաղորդագրությունը՝ {date}", "ru": "последнее сообщение: {date}"},
    "notes_failed": {"en": "could not read: {count}", "hy": "չկարողացա կարդալ՝ {count}", "ru": "не удалось прочитать: {count}"},
    "notes_off_for_you": {"en": "switched off", "hy": "անջատված է", "ru": "выключен"},
    "notes_press": {"en": "Press a chat to see its titles.", "hy": "Վերնագրերը տեսնելու համար սեղմիր չաթի վրա։", "ru": "Нажми на чат, чтобы увидеть заголовки."},
    "no_titles": {"en": "No titles yet.", "hy": "Դեռ վերնագրեր չկան։", "ru": "Заголовков пока нет."},
    "links_hint": {
        "en": "Telegram has no links to messages in small groups. To get them, open the group settings and make the chat history visible for new members. "
        "Links then work for new messages.",
        "hy": "Փոքր խմբերում Telegram-ը հաղորդագրությունների հղումներ չունի։ Որ լինեն, խմբի կարգավորումներում նոր անդամների համար տեսանելի դարձրու չաթի պատմությունը։ "
        "Հղումները կաշխատեն նոր հաղորդագրությունների համար։",
        "ru": "В небольших группах в Telegram нет ссылок на сообщения. Чтобы они появились, открой настройки группы и сделай историю чата видимой для новых участников. "
        "Ссылки будут работать для новых сообщений.",
    },
    "back": {"en": "◂ Back", "hy": "◂ Հետ", "ru": "◂ Назад"},
    # ------------------------------------------- questions about the notes
    "ask_failed": {
        "en": "❌ Something went wrong. Please ask again.", "hy": "❌ Ինչ-որ բան սխալ գնաց։ Հարցրու նորից։", "ru": "❌ Что-то пошло не так. Спроси ещё раз.",
    },
    "sources": {"en": "📎 Sources", "hy": "📎 Աղբյուրներ", "ru": "📎 Источники"},
    "no_originals": {
        "en": "I can't show these posts. They were changed, or you are not in that chat any more.",
        "hy": "Չեմ կարող ցույց տալ այս գրառումները։ Դրանք փոխվել են, կամ դու այլևս այդ չաթում չես։",
        "ru": "Не могу показать эти сообщения. Их изменили, или тебя больше нет в этом чате.",
    },
    "looking": {"en": "📚 Looking in the notes…", "hy": "📚 Փնտրում եմ նշումներում…", "ru": "📚 Ищу в записях…"},
    "in_line": {
        "en": "⏳ I am answering other questions. Yours is number {place} in line.",
        "hy": "⏳ Պատասխանում եմ ուրիշ հարցերի։ Քո հերթի համարը՝ {place}։",
        "ru": "⏳ Я отвечаю на другие вопросы. Твой номер в очереди: {place}.",
    },
    "too_many": {
        "en": "You already have {most} questions in line. Please wait for an answer first.",
        "hy": "Արդեն {most} հարց ունես հերթում։ Նախ սպասիր պատասխանի։",
        "ru": "У тебя уже {most} вопроса в очереди. Сначала дождись ответа.",
    },
    "ask_example": {
        "en": "Write your question, for example: <code>/ask what is fine-tuning?</code>",
        "hy": "Գրիր հարցդ, օրինակ՝ <code>/ask ի՞նչ է ինտերվալը</code>",
        "ru": "Напиши вопрос, например: <code>/ask что такое интервал?</code>",
    },
    "no_chats": {
        "en": "I have no notes for you. Add me to a chat with notes, and I collect what is posted there.\n\nFor a lesson plan, send me slides.",
        "hy": "Քեզ համար նշումներ չունեմ։ Ավելացրու ինձ նշումներով չաթում, և ես կհավաքեմ այն, ինչ այնտեղ կգրվի։\n\nԴասի պլանի համար ուղարկիր սլայդներ։",
        "ru": "У меня нет записей для тебя. Добавь меня в чат с записями, и я буду собирать то, что там пишут.\n\nДля плана урока пришли слайды.",
    },
    "all_off": {
        "en": "All your chats are switched off. /chats switches them on again.",
        "hy": "Քո բոլոր չաթերն անջատված են։ Նորից միացնելու համար՝ /chats",
        "ru": "Все твои чаты выключены. Включить их снова: /chats",
    },
    "from_notes": {"en": "From the notes", "hy": "Նշումներից", "ru": "Из записей"},
    "from_topics": {"en": "the list of topics: /notes", "hy": "թեմաների ցանկը՝ /notes", "ru": "список тем: /notes"},
    "unreadable": {
        "en": "I could not read it, please look", "hy": "չկարողացա կարդալ, ինքդ նայիր", "ru": "не удалось прочитать, посмотри сам",
    },
    "nothing": {
        "en": "I found nothing about this in your notes.", "hy": "Քո նշումներում սրա մասին ոչինչ չգտա։", "ru": "В твоих записях об этом ничего нет.",
    },
    "closest": {
        "en": "Your notes do not answer this. The closest places are:",
        "hy": "Քո նշումներում սրա պատասխանը չկա։ Ամենամոտ տեղերն են՝",
        "ru": "В твоих записях нет ответа на это. Самые близкие места:",
    },
    "originals": {"en": "📎 Show the originals", "hy": "📎 Ցույց տալ բնօրինակները", "ru": "📎 Показать оригиналы"},
    # ------------------------------------------------------------ quiz
    "quiz_no_notes": {
        "en": "I have no notes to ask about yet. Add me to a chat with notes, and I collect what is posted there.",
        "hy": "Դեռ նշումներ չունեմ, որ հարցեր տամ։ Ավելացրու ինձ նշումներով չաթում, և ես կհավաքեմ այն, ինչ այնտեղ կգրվի։",
        "ru": "У меня пока нет записей для вопросов. Добавь меня в чат с записями, и я буду собирать то, что там пишут.",
    },
    "quiz_length": {
        "en": "🧠 <b>How long should the quiz be?</b>\nChoose or write the number of questions, up to {most}.",
        "hy": "🧠 <b>Քանի՞ հարց լինի թեստում</b>\nԸնտրիր կամ գրիր հարցերի թիվը՝ մինչև {most}։",
        "ru": "🧠 <b>Сколько вопросов должно быть в тесте?</b>\nВыбери или напиши число, не больше {most}.",
    },
    "short": {"en": "short", "hy": "կարճ", "ru": "короткий"},
    "long": {"en": "long", "hy": "երկար", "ru": "длинный"},
    "quiz_number": {
        "en": "How many questions? Please send a number from 1 to {most}.",
        "hy": "Քանի՞ հարց։ Ուղարկիր թիվ՝ 1-ից {most}։",
        "ru": "Сколько вопросов? Пришли число от 1 до {most}.",
    },
    "quiz_chats": {
        "en": "💬 <b>Which chats should it include?</b>", "hy": "💬 <b>Ո՞ր չաթերից լինեն հարցերը</b>", "ru": "💬 <b>Из каких чатов брать вопросы?</b>",
    },
    "quiz_use_buttons": {
        "en": "Please choose the chats with the buttons, then press Continue.",
        "hy": "Ընտրիր չաթերը կոճակներով, հետո սեղմիր «Շարունակել»։",
        "ru": "Выбери чаты кнопками, потом нажми «Продолжить».",
    },
    "quiz_one_chat": {"en": "Please choose at least one chat.", "hy": "Ընտրիր գոնե մեկ չաթ։", "ru": "Выбери хотя бы один чат."},
    "continue": {"en": "Continue ▶", "hy": "Շարունակել ▶", "ru": "Продолжить ▶"},
    "quiz_about": {"en": "📚 <b>What should I ask about?</b>", "hy": "📚 <b>Ինչի՞ մասին հարցնեմ</b>", "ru": "📚 <b>О чём спрашивать?</b>"},
    "quiz_all": {"en": "Everything ({count} topics)", "hy": "Ամեն ինչի ({count} թեմա)", "ru": "Обо всём (тем: {count})"},
    "quiz_my_list": {"en": "Only my list of topics", "hy": "Միայն իմ թեմաների", "ru": "Только мои темы"},
    "quiz_list": {
        "en": "📝 <b>Send me the topics.</b> Write your own list, one topic per line, like the questions for an exam. "
        "Or send numbers from here, for example <code>1-3, 7</code>.",
        "hy": "📝 <b>Ուղարկիր թեմաները։</b> Գրիր քո ցանկը՝ ամեն տողում մեկ թեմա, օրինակ՝ քննության հարցերը։ "
        "Կամ ուղարկիր համարներ այստեղից, օրինակ՝ <code>1-3, 7</code>։",
        "ru": "📝 <b>Пришли темы.</b> Напиши свой список, по одной теме в строке, например вопросы к экзамену. "
        "Или пришли номера отсюда, например <code>1-3, 7</code>.",
    },
    "and_more": {"en": "… and {count} more", "hy": "… և ևս {count}", "ru": "… и ещё {count}"},
    "quiz_no_topics": {
        "en": "I found no topics in this message. Send numbers from the list, or one topic per line.",
        "hy": "Այս հաղորդագրության մեջ թեմա չգտա։ Ուղարկիր համարներ ցանկից կամ ամեն տողում մեկ թեմա։",
        "ru": "В этом сообщении нет тем. Пришли номера из списка или по одной теме в строке.",
    },
    "topics": {"en": "{count} topics", "hy": "{count} թեմա", "ru": "тем: {count}"},
    "quiz_writing": {
        "en": "✍️ I am writing {count} questions about {about}. The first one takes about 20 seconds, the others come while you answer.\n\n"
        "During the quiz you can write to me about a question, in any language: I explain it or translate it.",
        "hy": "✍️ Գրում եմ {count} հարց ({about})։ Առաջինը պատրաստ կլինի մոտ 20 վայրկյանից, մյուսները կգրեմ, մինչ դու կպատասխանես։\n\n"
        "Թեստի ընթացքում կարող ես ինձ գրել հարցի մասին՝ ցանկացած լեզվով. կբացատրեմ կամ կթարգմանեմ։",
        "ru": "✍️ Пишу вопросы: {count} ({about}). Первый будет готов примерно через 20 секунд, остальные появятся, пока ты отвечаешь.\n\n"
        "Во время теста можно написать мне о вопросе на любом языке: я объясню или переведу.",
    },
    "quiz_stop": {"en": "🏁 Finish early", "hy": "🏁 Ավարտել", "ru": "🏁 Закончить"},
    "quiz_failed": {
        "en": "❌ Something went wrong while I wrote the questions.", "hy": "❌ Հարցերը գրելիս սխալ տեղի ունեցավ։", "ru": "❌ При создании вопросов произошла ошибка.",
    },
    "quiz_not_sent": {"en": "I could not send the next question.", "hy": "Չկարողացա ուղարկել հաջորդ հարցը։", "ru": "Не удалось отправить следующий вопрос."},
    "next": {"en": "Next ▶", "hy": "Հաջորդը ▶", "ru": "Дальше ▶"},
    "quiz_still": {"en": "✍️ I am still writing the next question…", "hy": "✍️ Դեռ գրում եմ հաջորդ հարցը…", "ru": "✍️ Ещё пишу следующий вопрос…"},
    "quiz_not_ready": {
        "en": "✍️ The first question is not ready yet. One moment, please.",
        "hy": "✍️ Առաջին հարցը դեռ պատրաստ չէ։ Մի փոքր սպասիր։",
        "ru": "✍️ Первый вопрос ещё не готов. Подожди немного.",
    },
    "quiz_busy": {
        "en": "One moment, I am still answering your last message.",
        "hy": "Մի պահ, դեռ պատասխանում եմ քո նախորդ հաղորդագրությանը։",
        "ru": "Минутку, я ещё отвечаю на твоё прошлое сообщение.",
    },
    "moment": {"en": "💬 One moment…", "hy": "💬 Մի պահ…", "ru": "💬 Минутку…"},
    "quiz_hint": {
        "en": "This is about the quiz. To search all notes: /ask and your question.",
        "hy": "Սա թեստի մասին է։ Բոլոր նշումներում փնտրելու համար՝ /ask և հարցդ։",
        "ru": "Это о тесте. Чтобы искать во всех записях: /ask и твой вопрос.",
    },
    "quiz_old": {
        "en": "This quiz is over. /quiz starts a new one.", "hy": "Այս թեստն ավարտված է։ Նորը սկսելու համար՝ /quiz", "ru": "Этот тест закончен. Начать новый: /quiz",
    },
    "original": {"en": "📎 Show the original", "hy": "📎 Ցույց տալ բնօրինակը", "ru": "📎 Показать оригинал"},
    "quiz_score": {"en": "{right} of {answered} right", "hy": "Ճիշտ է {answered}-ից {right}-ը", "ru": "Верно {right} из {answered}"},
    "quiz_empty": {"en": "No questions this time", "hy": "Այս անգամ հարցեր չեղան", "ru": "В этот раз без вопросов"},
    "quiz_again": {"en": "Look at these again", "hy": "Սրանք նորից նայիր", "ru": "Посмотри это ещё раз"},
    "quiz_perfect": {"en": "Nothing missed. 👏", "hy": "Ոչ մի սխալ։ 👏", "ru": "Ни одной ошибки. 👏"},
    "quiz_missing": {"en": "Not in your notes", "hy": "Քո նշումներում չկա", "ru": "Нет в твоих записях"},
    "quiz_repeat": {"en": "🔁 Repeat what I missed ({count})", "hy": "🔁 Կրկնել սխալները ({count})", "ru": "🔁 Повторить ошибки ({count})"},
    "quiz_new": {"en": "/quiz starts a new one.", "hy": "Նոր թեստի համար՝ /quiz", "ru": "Новый тест: /quiz"},
}


def t(language: str, key: str, **values) -> str:
    """The text in this language. English before the person has chosen one."""
    return TEXTS[key][language or "en"].format(**values)
