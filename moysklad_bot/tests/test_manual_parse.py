import pytest

from handlers.manual import parse_item_lines


@pytest.mark.parametrize("line,name,qty", [
    ("coca-cola 0.5 x 10", "coca-cola 0.5", 10),
    ("fanta x 5", "fanta", 5),
    ("FANTA X 5", "FANTA", 5),            # katta X oldin IndexError berardi
    ("fanta x5", "fanta", 5),
    ("fanta х 3", "fanta", 3),            # kirill 'х'
    ("fanta × 2,5", "fanta", 2.5),
    ("fanta", "fanta", 1),
    ("tex 5", "tex 5", 1),                # nom oxiridagi 'x' ajratuvchi emas
    ("Pack 2 x 6 x 3", "Pack 2 x 6", 3),
    ("fanta x 0", "fanta", 1),            # nol miqdor hech qachon o'tmaydi -> 1
])
def test_parse_lines(line, name, qty):
    items = parse_item_lines(line)
    assert len(items) == 1
    assert (items[0]["name"], items[0]["quantity"]) == (name, qty)


def test_blank_lines_ignored_and_multiline():
    items = parse_item_lines("\n  a x 2 \n\n b \n")
    assert [(i["name"], i["quantity"]) for i in items] == [("a", 2), ("b", 1)]


def test_empty():
    assert parse_item_lines("   \n ") == []
