#!/usr/bin/env python3
"""生成手机端看板数据快照（供 GitHub Pages 静态托管）。

由 GitHub Actions 定时调用：读取 Secrets 里的登录态，跑与电脑版完全相同的
Python 引擎（backend/core/*.pyc），把结果裁剪成前端需要的字段，AES-GCM 加密
后写入 docs/data.enc。

数据本身不含任何凭证；页面需要用 URL 里的口令解密才能看到内容。
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

# GitHub Actions 的机器跑在 UTC。引擎按北京时间判断“当前属于哪个时段、
# 今天是否已切日”，不校正会整体偏移 8 小时，所有时段状态和数字都会错。
# 必须在导入 core 之前设置。
os.environ["TZ"] = "Asia/Shanghai"
time.tzset()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

# 前端实际使用的字段，其余明细（rows/bySite 等）会让每份快照涨到 240KB，
# 而这里只需约 2KB，可以把仓库体积增长压到最低。
#
# 字段口径（与电脑版引擎一致，不可混用）：
#   sch  应排 —— 时段排班人数
#   att  到岗 —— 实际有效出勤
#   ok   达标 —— 到岗且达到该时段完单/时长门槛
#   fail 未达标 —— 到岗但未达门槛（**不是缺勤**）
#   reach 未达产 —— 时段进行中、尚未判定的部分
#   未到岗 = sch - att（引擎不直接给，由前端算）
# 恒等关系：att ≈ ok + fail + reach
PERIOD_FIELDS = ("name", "sch", "att", "ok", "fail", "reach", "orders", "state")
TOTAL_FIELDS = ("sch", "att", "ok", "fail", "reach")


def main() -> int:
    cookie = (os.environ.get("AEOLUS_COOKIE") or "").strip()
    if not cookie:
        print("错误：未配置 AEOLUS_COOKIE", file=sys.stderr)
        return 2

    passphrase = (os.environ.get("PAGE_KEY") or "").strip()
    if len(passphrase) < 8:
        print("错误：未配置 PAGE_KEY（至少 8 字符）", file=sys.stderr)
        return 2

    from core import att_board

    logs = []
    result = att_board.build(cookie=cookie, now=None, log=logs)
    if not result.get("ok"):
        print("引擎返回失败：%s" % result.get("err"), file=sys.stderr)
        for line in logs[-10:]:
            print("  " + str(line), file=sys.stderr)
        return 3

    board = result.get("board6") or result
    periods = board.get("periods") or []
    if not periods:
        print("错误：引擎返回的时段为空", file=sys.stderr)
        return 4

    total = board.get("total") or {}
    payload = {
        "ts": board.get("ts"),
        "now": board.get("now"),
        "ageMin": board.get("ageMin"),
        "source": board.get("source"),
        "total": {k: total.get(k) for k in TOTAL_FIELDS},
        "periods": [{k: p.get(k) for k in PERIOD_FIELDS} for p in periods],
        "builtAt": logs[-1] if logs else None,
    }

    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 150_000, 32)
    iv = os.urandom(12)
    sealed = salt + iv + AESGCM(key).encrypt(iv, raw, None)

    dest = ROOT / "docs" / "data.enc"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(sealed)

    print("时段数：%d" % len(periods))
    print("总览：应排 %s / 到岗 %s / 达标 %s / 未达标 %s / 未到岗 %s"
          % (total.get("sch"), total.get("att"), total.get("ok"), total.get("fail"),
             max(0, (total.get("sch") or 0) - (total.get("att") or 0))))
    print("明文 %d 字节 → 加密后 %d 字节 → %s" % (len(raw), len(sealed), dest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
