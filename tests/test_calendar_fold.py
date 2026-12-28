"""ICS folding never splits a character, wherever the fold lands (export/calendar._fold)."""
from app.export import calendar


def test_fold_lands_on_every_byte_of_a_multibyte_character():
    # An en dash is three octets: shift it across both fold points (75 and 75+74)
    # so the cut falls before, inside and after it. A lead byte left at the end of
    # a chunk made every sync walk over the trip answer 500.
    for pad in range(60, 160):
        line = "SUMMARY:" + "a" * pad + "Madrid – Chamartín" + "b" * 40
        folded = calendar._fold(line)
        parts = folded.split("\r\n")
        assert all(len(p.encode("utf-8")) <= 75 for p in parts)
        assert parts[0] + "".join(p[1:] for p in parts[1:]) == line
