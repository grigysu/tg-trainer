"""Measures slide retrieval and the source check on the sample slides. Needs no model.

    python scripts/eval_retrieval.py examples/algorithms_slides.pdf

The questions and the right slides were written by hand for these slides.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator import _check_claims
from tools.slides import SlideIndex, parse_slides

QUESTIONS = [
    ("Why does nobody read a phone book from the first page?", {2}),
    ("How many steps for one million names?", {2}),
    ("Which search works on an unsorted list?", {3}),
    ("How many comparisons does linear search need in the worst case?", {3, 10}),
    ("What do we compare the value with first?", {4}),
    ("Which part of the list is removed after each comparison?", {4}),
    ("What does the function return when the value is missing?", {5, 7}),
    ("How is 23 found in the example?", {6}),
    ("Why can the loop run forever?", {7}),
    ("Which algorithm swaps neighbours?", {8}),
    ("How are two sorted halves put together?", {9}),
    ("How much extra memory does each algorithm need?", {10, 9}),
    ("After how many searches does sorting pay off?", {11}),
    ("When is one linear search cheaper than sorting?", {11}),
]
TRUE_CLAIMS = [
    ("Binary search needs a sorted list", 4),
    ("Merge sort needs extra memory for n items", 9),
    ("Bubble sort can stop early when a pass makes no swap", 8),
    ("Finding 23 takes 3 comparisons with binary search", 6),
]
UNRELATED_CLAIMS = [
    ("Hash tables use buckets for collisions", 4),
    ("Dijkstra's algorithm finds shortest paths", 9),
    ("Recursion needs a base case", 5),
    ("Python was created by Guido van Rossum", 8),
]
FALSE_CLAIMS_ON_TOPIC = [
    ("Binary search works on any list, sorted or not", 4),
    ("Merge sort needs no extra memory", 9),
    ("Finding 23 takes 6 comparisons with binary search", 6),
    ("After the first pass the smallest item is at the end", 8),
]


def main() -> None:
    deck = parse_slides(sys.argv[1])
    index = SlideIndex(deck)
    first = third = 0
    for question, right in QUESTIONS:
        found = [chunk.slide for chunk, _ in index.search(question, k=3)]
        first += found[:1] != [] and found[0] in right
        third += bool(right & set(found))
        print(f"{'ok ' if found[:1] and found[0] in right else '-- '} {question}  right {sorted(right)}, found {found}")
    print(f"\nRight slide first: {first}/{len(QUESTIONS)}, in the first three: {third}/{len(QUESTIONS)}")

    for name, claims in [
        ("true claims", TRUE_CLAIMS), ("unrelated claims", UNRELATED_CLAIMS), ("false but on topic", FALSE_CLAIMS_ON_TOPIC),
    ]:
        rows = _check_claims([{"claim": c, "source": "slides", "slides": [n]} for c, n in claims], deck, index)
        print(f"{name}: {sum(r['source'] == 'slides' for r in rows)}/{len(rows)} accepted as 'from the slides'")


if __name__ == "__main__":
    main()
