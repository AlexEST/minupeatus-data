from __future__ import annotations

import unittest

from minupeatus_data.normalize import normalize

# TZ Appendix A control pairs: the query must find the stop or area.
APPENDIX_A_PAIRS = [
    ("Йыхви", "Jõhvi"),
    ("Johvi", "Jõhvi"),
    ("johvi", "Jõhvi"),
    ("Кохтла-Ярве", "Kohtla-Järve"),
    ("Силламяэ", "Sillamäe"),
    ("Нарва-Йыэсуу", "Narva-Jõesuu"),
    ("Таллин", "Tallinn"),
    ("Таллинн", "Tallinn"),
    ("Пярну", "Pärnu"),
    ("Вильянди", "Viljandi"),
    ("Кивиыли", "Kiviõli"),
    ("Тойла", "Toila"),
    ("Мустамяэ", "Mustamäe"),
    ("Ыйсмяэ", "Õismäe"),
    ("Юри", "Jüri"),
    ("Хаапсалу", "Haapsalu"),
]


def found_by(query: str, name: str) -> bool:
    """TZ §9.5: the normalized query matches the start of any word of the normalized name."""
    q, n = normalize(query), normalize(name)
    return any(n.startswith(q, i) for i in range(len(n)) if i == 0 or n[i - 1] == " ")


class AppendixATest(unittest.TestCase):
    def test_every_control_pair_is_found(self) -> None:
        for query, name in APPENDIX_A_PAIRS:
            with self.subTest(query=query, name=name):
                self.assertTrue(found_by(query, name), f"{normalize(query)!r} vs {normalize(name)!r}")

    def test_query_finds_longer_names_from_their_word_starts(self) -> None:
        self.assertTrue(found_by("Таллин", "Tallinna bussijaam"))
        self.assertTrue(found_by("бусси", "Tallinna bussijaam"))
        self.assertFalse(found_by("ллин", "Tallinna bussijaam"))


class RulesTest(unittest.TestCase):
    def test_case_hyphens_and_punctuation_become_single_spaces(self) -> None:
        self.assertEqual(normalize("  Kohtla-Järve,  BUSSIJAAM. "), "kohtla iarve busiam")

    def test_estonian_letters_lose_their_marks(self) -> None:
        self.assertEqual(normalize("õäöüšž"), "oaousz")

    def test_ya_depends_on_what_precedes_it(self) -> None:
        self.assertEqual(normalize("Яма"), "iama")  # word start -> ja
        self.assertEqual(normalize("Пярну"), "parnu")  # after a consonant -> a
        self.assertEqual(normalize("Майя"), "maia")  # after й (a consonant) -> a
        self.assertEqual(normalize("Ая"), "aia")  # after a vowel -> ja
        self.assertEqual(normalize("Вилья"), "vilia")  # after ь -> ja, then ь dropped

    def test_yo_yu_and_hard_sign(self) -> None:
        self.assertEqual(normalize("Ёлка"), "iolka")
        self.assertEqual(normalize("Юри"), "iuri")
        self.assertEqual(normalize("Подъезд"), "podezd")

    def test_y_becomes_i_and_doubled_letters_collapse_but_not_digits(self) -> None:
        self.assertEqual(normalize("Tyyy Saare 11"), "ti sare 11")


if __name__ == "__main__":
    unittest.main()
