"""
Word Frequency Analyzer
========================
Reads a text file and prints the 10 most frequent words.

Rules:
  - Case-insensitive comparison
  - Punctuation and special characters are ignored
  - Only alphabetic tokens are counted

Usage:
    python word_frequency.py <input.txt>
"""

import sys
import re
from collections import Counter


def count_words(text: str) -> Counter:
    """
    Extracts all words from text and counts their frequency.

    re.findall(r'[a-z]+') handles stripping punctuation and special
    characters in one step — only pure alphabetic sequences are kept.
    """
    words = re.findall(r"[a-záéíóúüñ]+", text.lower()) 
    return Counter(words)


def print_top_words(counter: Counter, n: int = 10) -> None:
    """Prints the top n words in a formatted table."""
    print(f"\n{'Rank':<6} {'Word':<20} {'Frequency':>10}")
    print("-" * 38)
    for rank, (word, freq) in enumerate(counter.most_common(n), start=1):
        print(f"{rank:<6} {word:<20} {freq:>10}")


def run(input_path: str) -> None:
    # NOTA DE ESCALABILIDAD: 
    # f.read() carga todo el archivo en memoria RAM. Es eficiente para archivos pequeños/medianos.
    # Para escalar a Big Data (ej. logs de 50GB), el enfoque cambiaría a lectura por bloques 
    # o línea por línea (for line in f:) actualizando el Counter de forma incremental 
    # para evitar un MemoryError.
    with open(input_path, encoding="utf-8") as f:
        text = f.read()
    counter = count_words(text)

    total_unique = len(counter)
    total_words  = sum(counter.values())
    print(f"File:          {input_path}")
    print(f"Total words:   {total_words}")
    print(f"Unique words:  {total_unique}")
    print_top_words(counter)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python word_frequency.py <input.txt>")
        sys.exit(1)
    run(sys.argv[1])
