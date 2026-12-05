"""Shared wording for recognized quantities and periods."""

SMALL_NUMBERS = dict(
    zip(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ],
        range(20),
        strict=True,
    )
)
TENS = dict(
    zip(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
        range(20, 100, 10),
        strict=True,
    )
)
_UNITS = "|".join(word for word, value in SMALL_NUMBERS.items() if 0 < value < 10)
NUMBER_WORDING = (
    rf"(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+)(?:\.[0-9]+)?|"
    rf"(?:{'|'.join(TENS)})(?:[ \u2010\u2011-]+(?:{_UNITS}))?|{'|'.join(SMALL_NUMBERS)}"
)
DURATION_UNIT_WORDING = r"minutes?|hours?|days?|weeks?|months?|years?"
