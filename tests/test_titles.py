import pytest

from aoidos.titles import tidy_title


@pytest.mark.parametrize("title, tidy", [
    ("BOOK I THE SHAPING OF CHANGES", "Book I: The Shaping of Changes"),
    ("BOOK II OF MORTAL CHILDREN AND IMMORTAL LUSTS",
     "Book II: Of Mortal Children and Immortal Lusts"),
    ("BOOK IX DESIRE, DECEIT, AND DIFFICULT DELIVERIES",
     "Book IX: Desire, Deceit, and Difficult Deliveries"),
    ("CHAPTER I. Down the Rabbit-Hole", "Chapter I: Down the Rabbit-Hole"),
    ("Chapter 12 — THE RABBIT-HOLE", "Chapter 12: The Rabbit-Hole"),
    ("CHAPTER TWENTY-ONE THE END", "Chapter Twenty-One: The End"),
    ("Chapter Five The Storm", "Chapter Five: The Storm"),
    ("CHAPTER XIV.", "Chapter XIV"),
    ("chapter iv", "Chapter IV"),
    ("PREFACE", "Preface"),
    ("HENRY VIII AND I", "Henry VIII and I"),
    ("WHO’S AFRAID OF D’ARTAGNAN?", "Who’s Afraid of D’Artagnan?"),
    ("CHAPTER II JONATHAN HARKER’S JOURNAL—continued",
     "Chapter II: Jonathan Harker’s Journal—continued"),
    ("PART ONE—The Old Buccaneer", "Part One: The Old Buccaneer"),
    ("A. A. MILNE: A LIFE", "A. A. Milne: A Life"),
])
def test_numbers_are_set_off_and_capitals_undone(title, tidy):
    assert tidy_title(title) == tidy
    assert tidy_title(tidy) == tidy


@pytest.mark.parametrize("title", [
    "Introduction by Bernard Knox", "1 Mongolia before the Mongol Empire", "Book I Loved",
    "Part 1 of 3", "Part 2 and Part 3", "Chapter 1.2 Results", "Chapter One Hundred", "NATO", "E M M A",
    "The FBI and the CIA", "Bookends", "Partings", "Acts of Faith", "1984", "",
])
def test_other_titles_stay_as_they_are(title):
    assert tidy_title(title) == title
