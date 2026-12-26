import pytest

from aoidos.years import say_years


@pytest.mark.parametrize("text, said", [
    ("In 1206, he won.", "In twelve oh six, he won."),
    ("It fell in 1258.", "It fell in twelve fifty-eight."),
    ("from 1200 to 1219", "from twelve hundred to twelve nineteen"),
    ("in 1000 and 2001", "in one thousand and two thousand one"),
    ("in 1054 and 2016", "in ten fifty-four and twenty sixteen"),
    ("Murid (1361–4)", "Murid (thirteen sixty-one to sixty-four)"),
    ("(1258–60)", "(twelve fifty-eight to sixty)"),
    ("1206–7", "twelve oh six to oh seven"),
    ("(1125–1234)", "(eleven twenty-five to twelve thirty-four)"),
    ("960–1125", "960 to eleven twenty-five"),
    ("in 428–31", "in 428 to 431"),
    ("in 1265/6", "in twelve sixty-five or sixty-six"),
    ("1312–1320/21", "thirteen twelve–thirteen twenty or twenty-one"),
    ("post-1250", "post-twelve fifty"),
    ("the 1240s and 1200s", "the twelve forties and twelve hundreds"),
    ("(r.1118–53)", "(reigned eleven eighteen to fifty-three)"),
    ("(d. c. 1120)", "(died around eleven twenty)"),
    ("4,000 men, 1,206 horses, $1500, 1206.5", "4,000 men, 1,206 horses, $1500, 1206.5"),
])
def test_years_are_written_as_they_are_said(text, said):
    assert say_years(text) == said
