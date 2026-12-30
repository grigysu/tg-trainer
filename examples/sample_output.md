# Binary Search and Sorting Algorithms

**Audience:** 1st-year computer science students who know basic Python  
**Duration:** 45 min  
**Slides:** algorithms_slides.pdf (12)

## Summary

This lecture introduces linear and binary search methods, highlighting how sorted lists allow for significantly faster data retrieval. It covers sorting techniques including bubble sort and merge sort, comparing their performance and memory requirements. Finally, it provides a framework for deciding when it is computationally worth to sort a list based on the number of intended searches.

## Learning objectives

- Explain the difference between linear and binary search complexity.
- Trace the steps of a binary search on a sorted list. *(slide 6)*
- Compare the time and memory trade-offs of bubble sort and merge sort. *(slides 8-10)*
- Choose whether to sort a list based on the number of expected searches. *(slide 11)*

## Main concepts

- **Linear search:** A method that looks at every item from left to right until the value is found, working on any list. *(slide 3)*
- **Binary search:** A method that repeatedly halves a sorted list by comparing the value with the middle item. *(slides 4-6)*
- **Bubble sort:** A sorting algorithm that compares and swaps neighboring items until the largest items are at the end. *(slide 8)*
- **Merge sort:** A sorting algorithm that splits a list into halves, sorts them, and merges them back together. *(slide 9)*
- **Algorithm comparison:** A comparison of search and sort algorithms based on best case, worst case, and extra memory. *(slide 10)*
- **Sorting trade-offs:** An analysis of when sorting is worth the initial cost based on the number of searches performed. *(slides 2, 11)*

## Prerequisites

- Basic programming knowledge (functions, loops, variables)
- Basic understanding of list/array indexing

## Timed plan

### 0-4 min · Introduction to Search and Sort

*introduction* *(slides 1-2)*

- **Teacher:** We will explore how sorting data allows for much faster searching, specifically comparing linear and binary search methods with bubble and merge sort.
- **Students:** Listen to the introduction and note the learning objectives.

### 4-12 min · Linear vs. Binary Search

*explanation* *(slides 3-4)*

- **Teacher:** Linear search checks every item from left to right, while binary search repeatedly halves a sorted list by comparing the value to the middle item.
- **Students:** Take notes on the best and worst-case comparisons for both methods.

### 12-21 min · Binary Search Implementation

*explanation* *(slides 5, 7)*

- **Teacher:** The binary search function uses a while loop with low and high pointers to narrow the search range, ensuring we move to the correct half after each comparison.
- **Students:** Follow the logic of the Python code and identify the variables used to track the search range.

### 21-29 min · Tracing Binary Search

*example* *(slide 6)*

- **Teacher:** In a list of 10 items, finding the value 23 requires 3 comparisons using binary search, whereas linear search would take 6.
- **Students:** Follow the step-by-step reduction of the search space in the example provided.

### 29-37 min · Sorting Algorithms and Trade-offs

*explanation* *(slides 8-10)*

- **Teacher:** Bubble sort swaps neighbors and is slow on long lists, while merge sort splits and merges halves but requires extra memory for the items.
- **Students:** Compare the best, worst, and memory cases of the four algorithms listed in the table (slides 8-10).

### 37-42 min · Sorting Decision Exercise

*exercise* *(slide 11)*

- **Teacher:** Determine if sorting is worth it for a list of 1,000 items when you need to perform 15 searches.
- **Students:** Calculate if 15 searches justify the 10,000 steps required to sort the list based on the provided threshold.

### 42-45 min · Summary

*recap* *(slide 12)*

- **Teacher:** We will conclude by reviewing the core requirements for binary search and the primary trade-off between bubble and merge sort.
- **Students:** Answer the following questions: 1. What is the main requirement for using binary search? 2. Which sorting algorithm requires extra memory? 3. How many searches are needed to make sorting worth it for 1,000 items?

## Exercises

**1. Sorting Decision Exercise** *(slide 11)*

Task: Given a list of 1,000 items, sorting takes about 10,000 steps. A binary search takes 10 steps, and a linear search takes 500 steps on average. If you need to perform 15 searches, is it worth sorting the list first?

Answer: No, because sorting pays off after about 20 searches.

## Useful links

1. [Binary Search - GeeksforGeeks](https://www.geeksforgeeks.org/dsa/binary-search/): It explains the binary search algorithm's logic of dividing a search space into halves to find a target in logarithmic time O(log N).
2. [Sort & Visualize — Interactive Sorting Algorithm Visualiser](https://sortandvisualize.com/): It provides an interactive visualizer to watch 10 classic sorting algorithms unfold in real time with step-by-step animation and live pseudocode execution.
3. [Merge Sort - GeeksforGeeks](https://www.geeksforgeeks.org/dsa/merge-sort/): It describes the Merge Sort divide and conquer approach and provides the specific recurrence relation T(n) for the algorithm.
4. [Python merge sort - recursive, bottom-up, heapq.merge, and ...](https://zetcode.com/python/merge-sort/): It explains various Python implementations of merge sort, including recursive, iterative, and heapq.merge, while noting its guaranteed O(n log n) running time.

## Source check

- Linear search works on any list, sorted or not. **[from the slides: slide 3]**
- Binary search requires the list to be sorted. **[from the slides: slides 4, 12]**
- Merge sort requires extra memory for n items. **[from the slides: slides 9-10]**
- Bubble sort swaps neighbors and is slow on long lists. **[from the slides: slides 8, 12]**
- A list of 1,000,000 names read one by one can take 1,000,000 steps. **[from the slides: slide 2]**
- It explains the binary search algorithm's logic of dividing a search space into halves to find a target in logarithmic time O(log N). **[from the web: https://www.geeksforgeeks.org/dsa/binary-search/]**
- It provides an interactive visualizer to watch 10 classic sorting algorithms unfold in real time with step-by-step animation and live pseudocode execution. **[from the web: https://sortandvisualize.com/]**
- It describes the Merge Sort divide and conquer approach and provides the specific recurrence relation T(n) for the algorithm. **[from the web: https://www.geeksforgeeks.org/dsa/merge-sort/]**
- It explains various Python implementations of merge sort, including recursive, iterative, and heapq.merge, while noting its guaranteed O(n log n) running time. **[from the web: https://zetcode.com/python/merge-sort/]**

## Notes

- The Armenian text is a draft by a small local model. Please proofread it before use.

---

# Binary Search և տեսակավորման ալգորիթմներ

**Լսարան:** 1st-year computer science students who know basic Python  
**Տևողություն:** 45 րոպե  
**Սլայդներ:** algorithms_slides.pdf (12)

## Համառոտ բովանդակություն

Այս Vorlesung-ը ներկայացնում է Linear search և Binary search մեթոդները՝ ընդգրկելով, թե ինչպես են տեսակավորված ցուցակները հնարավորություն տալիս տվյալները զգալիորեն արագ հավաքել։ Այն ընդգրկում է տեսակավորման մեթոդները, ներառյալ Bubble sort-ը և Merge sort-ը՝ համեմատելով դրանց արդյունավետությունը և հիշողության պահանջները։ Վերջում այն տրամադրում է հիմք՝ որոշելու համար, թե երբ է հաշվարկային տեսանկյունից արժեքավոր տեսակավորել ցուցակը՝ հիմնվելով նախատեսված որոնումների քանակի վրա։

## Ուսումնական նպատակներ

- Բացատրեք linear search և binary search ողջացության (complexity) միջև տարբերությունը։
- Հետևեք binary search-ի քայլերին սորտավորված ցուցակում։ *(սլայդ 6)*
- Համեմատեք bubble sort և merge sort-ի ժամանակային և հիշողության տրդումները (trade-offs)։ *(սլայդներ 8-10)*
- Ընտրեք՝ սորտավորելուց, թե ոչ, ըստ սպասվող որոնումների քանակի։ *(սլայդ 11)*

## Հիմնական հասկացություններ

- **Linear search:** Մեթոդ, որը ստուգում է յուրաքանչյուր տարր՝ ձախից աջ, մինչև արժեքը չգտնվի, և աշխատում է ցանկացած ցուցակի հետ։ *(սլայդ 3)*
- **Binary search:** Մեթոդ, որը կրկնակի է կրճատում տեսակավորված ցուցակը՝ համեմատելով արժեքը կենտրոնական տարրի հետ։ *(սլայդներ 4-6)*
- **Bubble sort:** Տեսակավորման ալգորիթմ, որը համեմատում և փոխում է հարևանդ տարրերը, մինչև ամենամեծ տարրերը չհասնեն վերջին մասին։ *(սլայդ 8)*
- **Merge sort:** Տեսակավորման ալգորիթմ, որը բաժանում է ցուցակը երկու մասի, տեսակավորում է դրանք և հետո միացնում միմյանց։ *(սլայդ 9)*
- **Ալգորիթմների համեմատություն:** Որոնման և տեսակավորման ալգորիթմների համեմատություն՝ հիմնված Best case, Worst case և Extra memory չափանիշների վրա։ *(սլայդ 10)*
- **Տեսակավորման զիջումները:** Անալիզ այն մասին, թե երբ տեսակավորումը արժանի է սկզբնական ծախսի՝ հիմնված իրականացված որոնումների քանակի վրա։ *(սլայդներ 2, 11)*

## Անհրաժեշտ նախնական գիտելիքներ

- Ծրագրավորման հիմնական գիտելիքներ (ֆունկցիաներ, ցիկլեր, փոփոխականներ)
- Ցուցակի/մասիվի ինդեքսավորման հիմնական պատկերացումներ

## Դասի ընթացքը

### 0-4 րոպե · Որոնման և տեսակավորման նախաբան

*ներածություն* *(սլայդներ 1-2)*

- **Դասախոս:** Մենք կուսումնասիրենք, թե ինչպես է տվյալների տեսակավորումը հնարավոր է դարձնում որոնումը շատ ավելի արագ. մասնավորապես՝ համեմատելով Linear search և Binary search մեթոդները Bubble sort և Merge sort ալգորիթմների հետ։
- **Ուսանողներ:** Լսեք նախաբանը և նշում արեք ուսուցման նպատակները։

### 4-12 րոպե · Linear search-ի և Binary search-ի համեմատություն

*բացատրություն* *(սլայդներ 3-4)*

- **Դասախոս:** Linear search-ը ստուգում է յուրաքանչյուր տարրը ձախից աջ, մինչդեռ Binary search-ը պարբերաբար կիսում է տեսակավորված ցուցակը՝ համեմատելով արժեքը կենտրոնական տարրի հետ։
- **Ուսանողներ:** Նշում արեք երկու մեթոդների համար Best case և Worst case համեմատությունները։

### 12-21 րոպե · Binary search-ի իրականացումը

*բացատրություն* *(սլայդներ 5, 7)*

- **Դասախոս:** Binary search ֆունկցիան օգտագործում է while ցիկլ՝ low և high ցուցիչներով որոնման տիրույթը սեղմելու համար՝ ապահովելով, որ մենք անցնենք ճիշտ կիսունքին յուրաքանչյուր համեմատությունից հետո։
- **Ուսանողներ:** Հետևեք Python կոդի տրամաբանությանը և բացահայտեք փոփոխականները, որոնք օգտագործվում են որոնման միջավայրը հետևելու համար։

### 21-29 րոպե · Binary search-ի հետևում

*օրինակ* *(սլայդ 6)*

- **Դասախոս:** 10 տարրից բաղկացած ցուցակում արժեքը 23 գտնելու համար binary search-ը պահանջում է 3 համեմատություն, մինչդեռ linear search-ը կխլի 6:
- **Ուսանողներ:** Հետևեք որոնման միջավայրի քայլ առ քայլ կրճատմանը տրված օրինակում։

### 29-37 րոպե · Տեսակավորման ալգորիթմներ և զիջումներ

*բացատրություն* *(սլայդներ 8-10)*

- **Դասախոս:** Bubble sort-ը փոխում է հարևանդներին և դանդաղ է երկար ցուցակների վրա, մինչդեռ merge sort-ը բաժանում և միավորում է կիսերը, բայց պահանջում է extra memory տարրերի համար։
- **Ուսանողներ:** Համեմատեք աղյուսակում նշված չորս ալգորիթմների best case, worst case և memory տեսակները (սլայդներ 8-10)։

### 37-42 րոպե · Տեսակավորման որոշման վարժություն

*վարժություն* *(սլայդ 11)*

- **Դասախոս:** Որոշեք, արժե՞ն է տեսակավորել 1,000 տարրից բաղկացած ցուցակը, երբ անհրաժեշտ է իրականացնել 15 Linear search:
- **Ուսանողներ:** Հաշվարկեք, արդյոք 15 Linear search-ը արդյոք հիմնավորում է ցուցակը տեսակավորելու համար անհրաժեշտ 10,000 քայլերը՝ հիմնվելով տրված շրջանաողակի վրա։

### 42-45 րոպե · Ամփոփում

*ամփոփում* *(սլայդ 12)*

- **Դասախոս:** Մենք կավարձրենք Binary search-ի հիմնական պահանջները և Bubble sort-ի ու Merge sort-ի միջև հիմնական փոխհատումը։
- **Ուսանողներ:** Պատասխանեք հետևյալ հարցերին. 1. Ո՞րն է Binary search օգտագործելու հիմնական պահանջը: 2. Ո՞ր տեսակավորման ալգորիթմն է պահանջում Extra memory: 3. Որքա՞ն Linear search է անհրաժեշտ, որպեսզի 1,000 տարրի համար տեսակավորումը արժեքավոր լինի։

## Վարժություններ

**1. Տեսակավորման որոշման վարժություն** *(սլայդ 11)*

Առաջադրանք: Տրված է 1,000 տարրից բաղկացած ցուցակ. տեսակավորումը զբաղեցնում է մոտ 10,000 քայլ։ Binary search-ը պահանջում է 10 քայլ, իսկ Linear search-ը՝ միջինում 500 քայլ։ Եթե անհրաժեշտ է իրականացնել 15 Linear search, արդյոք արժեի նախքան տեսակավորել ցուցակը։

Պատասխան: Ոչ, քանի որ տեսակավորումը արժեքավոր է դառնում միայն մոտ 20 Linear search-ից հետո։

## Օգտակար հղումներ

1. [Binary Search - GeeksforGeeks](https://www.geeksforgeeks.org/dsa/binary-search/): Այն բացատրում է binary search ալգորիթմի տրամաբանությունը, որը բաժանում է որոնման տարածքը երկու մասի՝ թիրախը գտնելու համար լոգարիթմիկ O(log N) ժամանակում։
2. [Sort & Visualize — Interactive Sorting Algorithm Visualiser](https://sortandvisualize.com/): Այն տրամադրում է ինտերակտիվ վիզուալիզատոր՝ 10 դասական սորտավորման ալգորիթմների իրական ժամանակում դիտելու համար՝ քայլ առ քայլ անիմացիայով և pseudocode-ի ուղղակի աշխատանքով։
3. [Merge Sort - GeeksforGeeks](https://www.geeksforgeeks.org/dsa/merge-sort/): Այն նկարագրում է Merge sort-ի divide and conquer մոտեցումը և տրամադրում է ալգորիթմի համար հատուկ T(n) recurrence relation-ը։
4. [Python merge sort - recursive, bottom-up, heapq.merge, and ...](https://zetcode.com/python/merge-sort/): Այն բացատրում է merge sort-ի տարբեր Python իրականացումները, ներառյալ recursive, iterative և heapq.merge տարբերակները՝ նշելով դրա երաշխավորված O(n log n) աշխատանքային ժամանակը։

## Աղբյուրների ստուգում

- Linear search-ը աշխատում է ցանկացած ցուցակի վրա՝ անկախ նրանից, տեսակավորված է այն, թե ոչ։ **[սլայդներից: սլայդ 3]**
- Binary search-ը պահանջում է, որ ցուցակը լինի սորտված։ **[սլայդներից: սլայդներ 4, 12]**
- Merge sort-ը պահանջում է Extra memory n տարրերի համար։ **[սլայդներից: սլայդներ 9-10]**
- Bubble sort-ը փոխում է հարևանդներին և դանդաղ է աշխատում երկար ցուցակների վրա։ **[սլայդներից: սլայդներ 8, 12]**
- 1,000,000 անվան ցուցակը, որը կարդացվում է մեկ մեկ, կարող է պահանջել 1,000,000 քայլ։ **[սլայդներից: սլայդ 2]**
- Այն բացատրում է binary search ալգորիթմի տրամաբանությունը, որը բաժանում է որոնման տարածքը երկու մասի՝ թիրախը գտնելու համար լոգարիթմիկ O(log N) ժամանակում։ **[համացանցից: https://www.geeksforgeeks.org/dsa/binary-search/]**
- Այն տրամադրում է ինտերակտիվ վիզուալիզատոր՝ 10 դասական սորտավորման ալգորիթմների իրական ժամանակում դիտելու համար՝ քայլ առ քայլ անիմացիայով և pseudocode-ի ուղղակի աշխատանքով։ **[համացանցից: https://sortandvisualize.com/]**
- Այն նկարագրում է Merge sort-ի divide and conquer մոտեցումը և տրամադրում է ալգորիթմի համար հատուկ T(n) recurrence relation-ը։ **[համացանցից: https://www.geeksforgeeks.org/dsa/merge-sort/]**
- Այն բացատրում է merge sort-ի տարբեր Python իրականացումները, ներառյալ recursive, iterative և heapq.merge տարբերակները՝ նշելով դրա երաշխավորված O(n log n) աշխատանքային ժամանակը։ **[համացանցից: https://zetcode.com/python/merge-sort/]**

## Նշումներ

- The Armenian text is a draft by a small local model. Please proofread it before use.
