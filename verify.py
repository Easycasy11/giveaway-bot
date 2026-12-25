#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""يتحقق من سحب مسابقة من ملف التذاكر اللي البوت بينشره.

كل سطر في الملف: <تذكرة> <رقم صاحبها في تليجرام>

مثال:
  python3 verify.py --tickets tickets-1.txt --hash <البصمة> --winners 2 --me 123456789
"""
import argparse, hashlib, sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickets", required=True, help="ملف التذاكر اللي اتنشر مع النتيجة")
    ap.add_argument("--hash", help="بصمة قائمة التذاكر المنشورة (اختياري)")
    ap.add_argument("--winners", type=int, default=1)
    ap.add_argument("--me", help="رقمك في تليجرام")
    ap.add_argument("--cid", help="رقم المسابقة (للتوضيح بس)")
    ap.add_argument("--nonce", help="المفتاح المنشور (للتوضيح بس)")
    a = ap.parse_args()

    raw = open(a.tickets, "rb").read()
    ok = True
    if a.hash:
        got = hashlib.sha256(raw).hexdigest()
        print("SHA256 للملف    :", got)
        print("البصمة المنشورة:", a.hash)
        ok = got == a.hash
        print("مطابقة         :", "أيوه ✅" if ok else "لأ ❌")

    rows = []
    for line in raw.decode().split("\n"):
        bits = line.split()
        if len(bits) == 2:
            rows.append((bits[0], bits[1]))
    rows.sort()
    owners = []
    for t, u in rows:
        if u not in owners:
            owners.append(u)

    print("عدد التذاكر     :", len(rows))
    print("عدد المشاركين   :", len(owners))
    print("الفايزين (أول %d):" % a.winners)
    for i, u in enumerate(owners[:a.winners], 1):
        print("  %d) صاحب التذكرة %s" % (i, u))

    if a.me:
        mine = [t for t, u in rows if u == str(a.me)]
        print()
        print("تذاكرك          :", len(mine))
        for t in mine:
            print("  •", t)
        print("انت من الفايزين  :", "أيوه 🎉" if str(a.me) in owners[:a.winners] else "لأ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
