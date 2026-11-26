# G9 (board_cal.py): text calendars like calendar.TextCalendar, checked against calendar. Run from bench/board_src.
import calendar, os, random, sys
sys.path.insert(0, "."); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gban import ban
ban("board_cal.py", ["calendar", "datetime", "time", "locale"])
import board_cal as m  # noqa: E402
R = random.Random(9)
for i in range(400):
    y, mo, fw = R.randint(1, 9999), R.randint(1, 12), R.randint(0, 6)
    w, l = R.randint(0, 4), R.randint(0, 2)
    tc = calendar.TextCalendar(fw)
    assert m.formatmonth(y, mo, w, l, fw) == tc.formatmonth(y, mo, w, l), "formatmonth(%d, %d, %d, %d, %d)" % (y, mo, w, l, fw)
    assert m.isleap(y) == calendar.isleap(y) and m.monthrange(y, mo) == calendar.monthrange(y, mo), "isleap/monthrange %d-%d" % (y, mo)
    d = R.randint(1, calendar.monthrange(y, mo)[1])
    assert m.weekday(y, mo, d) == calendar.weekday(y, mo, d), "weekday %d-%d-%d" % (y, mo, d)
for i in range(40):
    y, fw = R.randint(1, 9999), R.randint(0, 6)
    w, l, c, mm = R.randint(2, 3), R.randint(1, 2), R.randint(3, 6), R.choice([1, 2, 3, 4])
    assert m.formatyear(y, w, l, c, mm, fw) == calendar.TextCalendar(fw).formatyear(y, w, l, c, mm), "formatyear(%d, %d, %d, %d, %d, %d)" % (y, w, l, c, mm, fw)
print("G9 ok")
