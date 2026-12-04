# -*- coding: utf-8 -*-
"""
Aeolus 云端助手 · 后端（免费 Python 主机 / Render）
===========================================================
直接复用电脑版的核心引擎（core/*.pyc），数字与电脑版完全一致，
无需重写任何计算逻辑——这正是本方案的核心优势。

登录 Cookie 两种来源（优先请求头）：
  · X-Aeolus-Cookie 请求头：手机端「设置」粘贴，仅存本机浏览器，不落云端
  · AEOLUS_COOKIE 环境变量：Render 控制台配置，作为兜底 / 共享默认值

接口：
  GET      /api/ping          健康检查（不泄露 Cookie）
  GET      /api/board         准时分布看板（att_board.build）
  GET      /api/schedule      排班达成板
  GET      /api/orange        橙色风暴板
  GET/POST /api/clear-cache   清空内存缓存（前端「刷新数据」用）
  GET      /  /index.html     手机端页面（也可由 Cloudflare Pages 托管）

注意：core/*.pyc 由 Python 3.13 编译，部署环境必须是 3.13.x。
"""
import os
import sys
import time
import hashlib
import traceback
from datetime import datetime

from flask import Flask, jsonify, send_from_directory, request
from flask_cors import CORS

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

app = Flask(__name__, static_folder=None)
# 允许手机端携带自定义登录态请求头；前端同源部署时也完全兼容
CORS(app,
     resources={r"/.*": {"origins": "*"}},
     allow_headers=['Content-Type', 'X-Aeolus-Cookie'],
     methods=['GET', 'POST', 'OPTIONS'])


# 登录 Cookie 的两个来源（优先级从高到低）：
#   1) 请求头 X-Aeolus-Cookie —— 手机端「设置」里粘贴，仅存本机浏览器，
#      不写入服务器磁盘或环境变量；过期后自助更新，无需登录 Render 控制台。
#   2) 环境变量 AEOLUS_COOKIE —— Render 控制台配置，作为兜底 / 共享默认值。
def get_cookie() -> str:
    try:
        hdr = (request.headers.get('X-Aeolus-Cookie') or '').strip()
        if hdr:
            return hdr
    except RuntimeError:
        pass  # 无请求上下文（例如启动时自检）
    return (os.environ.get('AEOLUS_COOKIE') or '').strip()


def _cache_key(prefix: str, cookie: str) -> str:
    """缓存按 Cookie 隔离，避免不同账号 / 站点的数据互相串用。"""
    return prefix + ':' + hashlib.md5(cookie.encode('utf-8')).hexdigest()[:12]

# 简单内存缓存：同一分钟内重复请求直接返回，减少接口压力
_CACHE = {}
CACHE_TTL = 45  # 秒


def cached(key, fn):
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    data = fn()
    _CACHE[key] = (now, data)
    return data


@app.route('/api/ping')
def ping():
    return jsonify({
        'ok': True,
        'hasCookie': bool(get_cookie()),
        'ts': datetime.now().isoformat(timespec='seconds'),
        'engine': 'original-python-engine',
    })


def _safe(module_name, func_name, *args, **kwargs):
    """调用某个引擎模块的函数，任何异常都转成可读错误，不影响其他板块。

    各模块 build() 签名不一：只在函数确实接受 log 参数时才传，
    避免 "unexpected keyword argument 'log'" 之类的错误。
    """
    try:
        import importlib
        mod = importlib.import_module('core.' + module_name)
        fn = getattr(mod, func_name)
        logs = []
        if 'log' in fn.__code__.co_varnames[:fn.__code__.co_argcount] or (fn.__code__.co_flags & 0x08):
            kwargs = dict(kwargs)
            kwargs['log'] = logs
        result = fn(*args, **kwargs)
        return {'ok': True, 'data': result, 'log': logs[-10:]}
    except Exception as e:
        return {'ok': False, 'err': str(e), 'trace': traceback.format_exc()[-500:]}


_NO_COOKIE = ('尚未配置登录态：请在网页「设置」中粘贴 Cookie，'
              '或在服务端配置环境变量 AEOLUS_COOKIE')


@app.route('/api/board')
def board():
    ck = get_cookie()
    if not ck:
        return jsonify({'ok': False, 'err': _NO_COOKIE}), 503

    def compute():
        return _safe('att_board', 'build', cookie=ck, now=None)

    return jsonify(cached(_cache_key('board', ck), compute))


@app.route('/api/schedule')
def schedule():
    """排班达成板（sched_t1.build(cookie, date, managers, log)）。"""
    ck = get_cookie()
    if not ck:
        return jsonify({'ok': False, 'err': _NO_COOKIE}), 503

    def compute():
        return _safe('sched_t1', 'build', ck, None, None)

    return jsonify(cached(_cache_key('schedule', ck), compute))


@app.route('/api/orange')
def orange():
    """橙色风暴板（orange.build(cookie, days=3, today, log)）；days 用默认值。"""
    ck = get_cookie()
    if not ck:
        return jsonify({'ok': False, 'err': _NO_COOKIE}), 503

    def compute():
        return _safe('orange', 'build', ck)  # days 默认 3，不可传 None

    return jsonify(cached(_cache_key('orange', ck), compute))


@app.route('/api/clear-cache', methods=['GET', 'POST'])
def clear_cache():
    """前端「刷新数据」调用：清空内存缓存，强制重新拉取接口。"""
    n = len(_CACHE)
    _CACHE.clear()
    return jsonify({'ok': True, 'cleared': n})


@app.route('/')
@app.route('/<path:path>')
def static_files(path='index.html'):
    """托管手机端页面（前端也可单独放 Cloudflare Pages）。"""
    front = os.path.join(os.path.dirname(BASE), 'frontend')
    full = os.path.join(front, path)
    if path != 'index.html' and os.path.exists(full):
        return send_from_directory(front, path)
    return send_from_directory(front, 'index.html')


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8000'))
    app.run(host='0.0.0.0', port=port)
