# -*- coding: utf-8 -*-
"""
Binance USDT 永续合约量化交易机器人 v4.9.20 (DeepSeek + Algo Service 适配)
- 适配 Binance 2025年12月9日 Algo Service API 变更
- 新增：Algo Service 止盈止损订单支持
- 修复：重复函数定义 + 参数名错误
"""
import json
from datetime import datetime, timedelta
import ccxt
import time
import logging
import configparser
import requests
import pandas as pd
import sys
import os
import re
import csv
from datetime import datetime, time as dtime
import traceback

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

HISTORY_CSV = 'trade_history.csv'
last_balance = None
TOTAL_PROFIT = 0.0

last_trade = {
    'symbol': '',
    'result': '',
    'bias': '',
    'last_close_timestamp': None,
    'no_signal_count': 0
}


def init_csv():
    if not os.path.exists(HISTORY_CSV):
        with open(HISTORY_CSV, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow(['时间', '币种', '方向', '开仓价', '平仓价', '数量', '盈亏(USDT)', '累计盈亏'])

recent_trade_history = []
MAX_TRADE_HISTORY = 10


def record_trade_result(symbol, bias, result, profit):
    global recent_trade_history
    recent_trade_history.append({
        'symbol': symbol,
        'bias': bias,
        'result': result,
        'profit': profit,
        'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    })
    if len(recent_trade_history) > MAX_TRADE_HISTORY:
        recent_trade_history = recent_trade_history[-MAX_TRADE_HISTORY:]


def count_consecutive_losses():
    count = 0
    for trade in reversed(recent_trade_history):
        if trade['result'] == 'loss':
            count += 1
        else:
            break
    return max(count, 3)


def get_recent_trades_summary():
    if not recent_trade_history:
        return "No recent trades available."

    lines = []
    for i, t in enumerate(recent_trade_history[-10:]):
        lines.append(
            f"  {i + 1}. {t['time']} | {t['symbol']} | {t['bias'].upper()} | "
            f"Result: {t['result'].upper()} | PnL: {t['profit']:+.4f} USDT"
        )

    consecutive_losses = count_consecutive_losses()
    summary = "\n".join(lines)
    summary += f"\n  Consecutive losses (from latest): {consecutive_losses}"

    return summary


def load_trade_history_from_csv():

    global recent_trade_history
    if not os.path.exists(HISTORY_CSV):
        return

    try:
        with open(HISTORY_CSV, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if not header:
                return

            rows = list(reader)
            recent_rows = rows[-MAX_TRADE_HISTORY:] if len(rows) > MAX_TRADE_HISTORY else rows

            for row in recent_rows:
                if len(row) < 7:
                    continue
                try:
                    trade_time = row[0]
                    trade_symbol = row[1]
                    trade_side = row[2].lower()
                    pnl = float(row[6])
                    result = 'profit' if pnl > 0 else 'loss'

                    recent_trade_history.append({
                        'symbol': trade_symbol,
                        'bias': trade_side,
                        'result': result,
                        'profit': pnl,
                        'time': trade_time
                    })
                except (ValueError, IndexError):
                    continue

        logger.info(f"从CSV加载了 {len(recent_trade_history)} 条历史交易记录")
    except Exception as e:
        logger.warning(f"加载历史交易记录失败: {e}")

def log_trade(symbol, side, entry_price, exit_price, qty, profit):
    global TOTAL_PROFIT
    TOTAL_PROFIT += profit
    with open(HISTORY_CSV, 'a', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow([
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            symbol, side.upper(), f"{entry_price:.6f}", f"{exit_price:.6f}", f"{qty:.6f}",
            f"{profit:+.6f}", f"{TOTAL_PROFIT:+.6f}"
        ])
    logger.info(f"累计盈亏: {TOTAL_PROFIT:+.6f} USDT")

CONFIG_FILE = 'config.ini'


def create_default_config():
    config = configparser.ConfigParser()
    config['SYMBOL'] = {
        'crypto_list': 'ETH,BTC,SOL,LAB,AI16Z,JELLYJELLY',
        'timeframe': '15m'
    }
    config['TRADE'] = {
        'position_usd': '110',
        'leverage': '20',
        'loop_interval': 'timeframe',
        'max_open_positions': '1',
        'tp_close_pct': '100',
        'avoid_us_market': 'true',
        'us_market_start': '20:30',
        'us_market_end': '22:30'
    }
    config['API'] = {
        'binance_key': 'YOUR_BINANCE_API_KEY',
        'binance_secret': 'YOUR_BINANCE_API_SECRET'
    }
    config['DEEPSEEK'] = {
        'api_key': 'YOUR_DEEPSEEK_API_KEY',
        'model': 'deepseek-chat'
    }
    config['PROXY'] = {
        'use_proxy': 'true',
        'host': '127.0.0.1',
        'port': '7890'
    }
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        config.write(f)
    logger.info(f"已生成配置文件: {CONFIG_FILE}")
    sys.exit(0)


def load_config():
    if not os.path.exists(CONFIG_FILE):
        create_default_config()

    config = configparser.ConfigParser()
    config.read(CONFIG_FILE, encoding='utf-8')

    try:
        symbol = config['SYMBOL']
        trade = config['TRADE']
        api = config['API']
        deepseek = config['DEEPSEEK']
        proxy = config['PROXY']

        tp_pct = trade.getfloat('tp_close_pct', 100)
        if tp_pct != 100:
            logger.error("当前版本只支持单一止盈，tp_close_pct 必须为 100")
            sys.exit(1)

        cfg = {
            'crypto_list': [c.strip().upper() for c in symbol.get('crypto_list', 'ETH').split(',') if c.strip()],
            'timeframe': symbol.get('timeframe', '15m'),
            'position_usd': float(trade.get('position_usd', 110)),
            'leverage': int(trade.get('leverage', 20)),
            'loop_interval': trade.get('loop_interval', 'timeframe').lower(),
            'max_open_positions': int(trade.get('max_open_positions', 1)),
            'binance_key': api.get('binance_key'),
            'binance_secret': api.get('binance_secret'),
            'deepseek_key': deepseek.get('api_key'),
            'deepseek_model': deepseek.get('model', 'deepseek-chat'),
            'use_proxy': config.getboolean('PROXY', 'use_proxy', fallback=True),
            'proxy_host': proxy.get('host', '127.0.0.1'),
            'proxy_port': proxy.get('port', '7890'),
            'tp_close_pct': tp_pct,

            'max_entry_deviation': trade.getfloat('max_entry_deviation', 0.004),  # 默认0.4%

            'avoid_us_market': trade.getboolean('avoid_us_market', fallback=True),
            'us_market_start': trade.get('us_market_start', '20:30'),
            'us_market_end': trade.get('us_market_end', '22:30'),
        }

        tf_map = {'1m': 60, '5m': 300, '15m': 900, '1h': 3600, '4h': 14400, '1d': 86400}
        if cfg['loop_interval'] == 'timeframe':
            cfg['loop_seconds'] = tf_map.get(cfg['timeframe'], 900)
        else:
            cfg['loop_seconds'] = max(int(cfg['loop_interval']), 60)

        missing = []
        if not cfg['binance_key'] or cfg['binance_key'].startswith('YOUR_'): missing.append('binance_key')
        if not cfg['binance_secret'] or cfg['binance_secret'].startswith('YOUR_'): missing.append('binance_secret')
        if not cfg['deepseek_key'] or cfg['deepseek_key'].startswith('YOUR_'): missing.append('deepseek_key')
        if not cfg['crypto_list']: missing.append('crypto_list')

        if missing:
            logger.error(f"配置缺失: {', '.join(missing)}")
            sys.exit(1)

        return cfg
    except Exception as e:
        logger.error(f"配置文件错误: {e}")
        sys.exit(1)


def should_skip_trading(cfg):
    now = datetime.now()
    weekday = now.weekday()
    current_time = now.time()

    if weekday == 59 and current_time >= dtime(6, 0):
        if not cfg.get('_weekend_shown', False):
            logger.info("周末休市（周六 06:00 起），程序暂停运行")
            cfg['_weekend_shown'] = True
        return True
    elif weekday == 69:  # 周日全天
        if not cfg.get('_weekend_shown', False):
            logger.info("周末休市，程序暂停运行")
            cfg['_weekend_shown'] = True
        return True
    else:
        cfg['_weekend_shown'] = False

    if cfg.get('avoid_us_market', True):
        start_str = cfg.get('us_market_start', '4:45')
        end_str = cfg.get('us_market_end', '22:15')
        try:
            start_h, start_m = map(int, start_str.split(':'))
            end_h, end_m = map(int, end_str.split(':'))
            start = dtime(start_h, start_m)
            end = dtime(end_h, end_m)

            in_market = start <= current_time <= end
            was_in_market = cfg.get('_in_us_market', False)

            if in_market and not was_in_market:
                logger.info(f"美股停盘时段 ({start_str}~{end_str} UTC+8)，暂停开仓避险")
                cfg['_in_us_market'] = True
            elif not in_market and was_in_market:
                logger.info("美股开盘，恢复正常扫描")
                cfg['_in_us_market'] = False

            return in_market
        except Exception as e:
            logger.warning(f"避险时间解析失败: {e}")
    return False

def confirm_start(cfg):
    print("\n" + "=" * 60)
    print("      量化交易机器人 v4.9.20 - 单一止盈版（100% 平仓）")
    print("=" * 60)
    print(f"监控币种: {', '.join(cfg['crypto_list'])}")
    print(f"时间框架: {cfg['timeframe']}")
    print(f"开仓价值: ${cfg['position_usd']}")
    print(f"杠杆: {cfg['leverage']}x")
    print(f"最大持仓: {cfg['max_open_positions']} 个")
    print(f"止盈设置: 单一止盈 {cfg['tp_close_pct']}%（100% 平仓）")
    print(f"循环间隔: {cfg['loop_seconds']} 秒")
    print(f"AI 模型: {cfg['deepseek_model']}")
    print(f"代理: {'启用' if cfg['use_proxy'] else '关闭'}")
    print("=" * 60)
    while True:
        choice = input("\n是否开始运行？(Y/N): ").strip().upper()
        if choice == 'Y': return True
        if choice == 'N': return False
        print("请输入 Y 或 N")

def build_exchange(cfg):
    proxy_url = f"http://{cfg['proxy_host']}:{cfg['proxy_port']}"
    config = {
        'apiKey': cfg['binance_key'],
        'secret': cfg['binance_secret'],
        'timeout': 30000,
        'enableRateLimit': True,
        'options': {
            'defaultType': 'future',
            'recvWindow': 60000,
            'adjustForTimeDifference': True,
        },
        'proxies': {'http': proxy_url, 'https': proxy_url} if cfg['use_proxy'] else None,
    }
    exchange = ccxt.binance(config)
    exchange.urls['api']['fapi'] = 'https://fapi.binance.com'

    try:
        pos_mode = exchange.fapiPrivateGetPositionSideDual()
        is_hedge = pos_mode.get('dualSidePosition', False)
        if isinstance(is_hedge, str):
            is_hedge = is_hedge.lower() == 'true'

        if is_hedge:
            logger.info("检测到双向持仓模式，正在切换为单向模式...")
            exchange.fapiPrivatePostPositionSideDual({'dualSidePosition': 'false'})
            logger.info("已切换为单向持仓模式")
        else:
            logger.info("当前已是单向持仓模式")
    except Exception as e:
        logger.warning(f"持仓模式检查/切换失败: {e}")
        logger.warning("如果有持仓未平，请先手动平仓后再切换")

    logger.info("Binance Future 初始化完成")
    return exchange

def safe_request(func, *args, max_retries=5, **kwargs):
    for attempt in range(max_retries):
        try:
            result = func(*args, **kwargs)
            if result is not None:
                return result
        except ccxt.BaseError as e:
            logger.warning(f"Binance 重试 {attempt + 1}/{max_retries}: {e}")
            if attempt == max_retries - 1:
                raise
            time.sleep(2 ** attempt)
    return None

def get_balance(exchange):
    try:
        balance = safe_request(exchange.fetch_balance, max_retries=5)
        info = balance.get('info', [{}])[0] if isinstance(balance.get('info'), list) else balance.get('info', {})
        total = float(info.get('totalWalletBalance', 0))
        avail = float(info.get('availableBalance', 0))
        logger.info(f"账户总资产: {total:.4f} USDT | 可用: {avail:.4f} USDT")
        return total, avail
    except Exception as e:
        logger.error(f"余额读取失败: {e}")
        return 0, 0

def create_order_with_retry(exchange, symbol, type, side, amount, price=None, params=None, max_retries=5):
    if params is None:
        params = {}
    for attempt in range(max_retries):
        try:
            order = exchange.create_order(symbol, type, side, amount, price, params)
            logger.info(f"{symbol.split('/')[0]} {type} 挂单成功: ID={order['id']}")
            return order
        except ccxt.OrderImmediatelyFillable as e:
            if 'triggerPrice' in params:
                trigger = params['triggerPrice']
                ticker = safe_request(exchange.fetch_ticker, symbol, max_retries=3)
                if not ticker:
                    time.sleep(2 ** attempt)
                    continue
                current = ticker['last']
                min_dist = current * 0.002
                if side == 'sell':
                    new_trigger = current - min_dist
                    if trigger >= current - min_dist * 0.9:
                        params['triggerPrice'] = new_trigger
                        logger.warning(f"{symbol.split('/')[0]} 止损价 {trigger:.6f} 太近，调整为 {new_trigger:.6f}")
                else:
                    new_trigger = current + min_dist
                    if trigger <= current + min_dist * 0.9:
                        params['triggerPrice'] = new_trigger
                        logger.warning(f"{symbol.split('/')[0]} 止损价 {trigger:.6f} 太近，调整为 {new_trigger:.6f}")
            time.sleep(2 ** attempt)
        except Exception as e:
            logger.warning(f"{symbol.split('/')[0]} {type} 挂单失败 [尝试 {attempt + 1}/{max_retries}]: {e}")
            if attempt == max_retries - 1:
                logger.error(f"{symbol.split('/')[0]} {type} 挂单彻底失败，跳过")
                return None
            time.sleep(2 ** attempt)
    return None

def create_algo_order(
        exchange,
        symbol,
        order_type,
        side,
        quantity,
        stop_price,
        working_type='MARK_PRICE',
        close_position=False,
        reduce_only=True,
        price_protect=True,
        max_retries=5
):

    symbol_clean = symbol.replace('/', '').replace(':USDT', '')
    algo_map = {
        'STOP_MARKET': 'STOP',
        'TAKE_PROFIT_MARKET': 'TAKE_PROFIT',
        'STOP': 'STOP',
        'TAKE_PROFIT': 'TAKE_PROFIT',
        'TRAILING_STOP_MARKET': 'TRAILING_STOP'
    }

    algo_type = algo_map.get(order_type.upper())
    if not algo_type:
        logger.error(f"{symbol} 未识别的订单类型: {order_type}")
        return None
    for attempt in range(max_retries):
        try:
            params = {
                'symbol': symbol_clean,
                'side': side.upper(),
                'positionSide': 'BOTH',
                'algoType': algo_type,   # ✅ 正确枚举
                'stopPrice': exchange.price_to_precision(symbol, stop_price),
                'workingType': working_type,
                'reduceOnly': reduce_only,
                'priceProtect': price_protect
            }

            if close_position:
                params['closePosition'] = True
            else:
                params['quantity'] = exchange.amount_to_precision(symbol, quantity)
            response = exchange.fapiPrivatePostAlgoOrder(params)
            order_id = response.get('orderId') or response.get('algoId')
            logger.info(
                f"{symbol} Algo {algo_type} 成功 | ID={order_id} | "
                f"触发价={stop_price:.6f} | 全仓={close_position}"
            )

            return {
                'id': order_id,
                'algoId': response.get('algoId'),
                'orderId': response.get('orderId'),
                'algoType': algo_type,
                'symbol': symbol,
                'side': side,
                'stopPrice': stop_price,
                'response': response
            }

        except ccxt.BaseError as e:
            error_msg = str(e)
            if '-2022' in error_msg or 'stop price' in error_msg.lower():
                ticker = safe_request(exchange.fetch_ticker, symbol, max_retries=3)
                if ticker and 'info' in ticker and 'markPrice' in ticker['info']:
                    current = float(ticker['info']['markPrice'])
                    min_dist = current * 0.003   # 0.3%

                    if side.upper() == 'SELL':
                        stop_price = current - min_dist
                    else:
                        stop_price = current + min_dist

                    logger.warning(
                        f"{symbol} 触发价太近，自动调整为 {stop_price:.6f}"
                    )

                time.sleep(2 ** attempt)
                continue

            if '-4500' in error_msg:
                logger.error(f"{symbol} algoType 无效: {error_msg}")
                return None

            logger.warning(
                f"{symbol} Algo失败 [尝试 {attempt + 1}/{max_retries}] {error_msg}"
            )

            if attempt == max_retries - 1:
                logger.error(f"{symbol} Algo订单彻底失败")
                return None

            time.sleep(2 ** attempt)

        except Exception as e:
            logger.warning(f"{symbol} Algo异常: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(2 ** attempt)

    return None


def cancel_algo_order(exchange, algo_id, symbol):
    try:
        symbol_clean = symbol.replace('/', '').replace(':USDT', '')

        params = {
            'symbol': symbol_clean,
            'algoId': str(algo_id)
        }

        response = exchange.fapiPrivateDeleteAlgoOrder(params)
        logger.info(f"{symbol} Algo订单 {algo_id} 已取消")
        return response
    except Exception as e:
        logger.warning(f"{symbol} 取消Algo订单失败: {e}")
        logger.warning(traceback.format_exc())
        return None


def cancel_all_algo_orders(exchange, symbol=None):

    try:
        params = {}
        if symbol:
            params['symbol'] = symbol.replace('/', '').replace(':USDT', '')

        response = exchange.fapiPrivateDeleteAlgoOpenOrders(params)

        if isinstance(response, list):
            count = len(response)
            logger.info(f"已取消 {count} 个 Algo 订单")
        else:
            logger.info(f"Algo订单取消结果: {response}")

        return response
    except Exception as e:
        logger.warning(f"取消所有Algo订单失败: {e}")
        logger.warning(traceback.format_exc())
        return None


def create_order_with_retry_v2(
        exchange,
        symbol,
        type,
        side,
        amount,
        price=None,
        params=None,
        max_retries=5
):
    if params is None:
        params = {}

    if type.upper() in [
        'STOP',
        'STOP_MARKET',
        'TAKE_PROFIT',
        'TAKE_PROFIT_MARKET'
    ]:

        stop_price = params.get('stopPrice') or params.get('triggerPrice')

        if not stop_price:
            logger.error(f"{symbol} 条件订单缺少 stopPrice")
            return None

        return create_algo_order(
            exchange=exchange,
            symbol=symbol,
            order_type=type,
            side=side,
            quantity=amount,
            stop_price=stop_price,
            working_type=params.get('workingType', 'MARK_PRICE'),
            close_position=params.get('closePosition', True),
            reduce_only=params.get('reduceOnly', True),
            price_protect=params.get('priceProtect', True),
            max_retries=max_retries
        )

    for attempt in range(max_retries):
        try:
            order = exchange.create_order(symbol, type, side, amount, price, params)
            logger.info(f"{symbol} 普通订单成功 ID={order['id']}")
            return order

        except Exception as e:
            logger.warning(f"{symbol} 普通订单失败 {attempt + 1}/{max_retries}: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(2 ** attempt)

    return None


# ==================== DeepSeek AI 分析 ====================
DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"


def get_ohlcv_usdm(cfg, symbol, timeframe=None, limit=100):
    proxy = f"http://{cfg['proxy_host']}:{cfg['proxy_port']}" if cfg.get('use_proxy') else None
    exchange = ccxt.binanceusdm({
        'enableRateLimit': True,
        'timeout': 30000,
        'options': {'defaultType': 'swap'},
        'proxies': {'http': proxy, 'https': proxy} if proxy else None,
    })

    if timeframe is None:
        timeframe = cfg['timeframe']

    pair = f"{symbol}/USDT"

    for attempt in range(3):
        try:
            ohlcv = exchange.fetch_ohlcv(pair, timeframe=timeframe, limit=limit)
            if ohlcv and len(ohlcv) > 0:
                logger.info(f"{symbol} {timeframe} K线获取成功，共 {len(ohlcv)} 根")
                return ohlcv
        except Exception as e:
            logger.warning(f"{symbol} {timeframe} K线获取失败 [尝试 {attempt + 1}/3]: {e}")
            time.sleep(3 + attempt * 2)

    logger.error(f"{symbol} {timeframe} K线获取彻底失败，返回 None")
    return None


def extract_json_block(text: str):
    start = text.find('{')
    if start == -1: return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except:
                    return None
    return None


def get_confidence(notes: str) -> int:
    if not notes: return 0
    patterns = [
        r'可信度\s*\(?(\d+)\)?',
        r'置信度\s*[:：]?\s*(\d+)',
        r'confidence\s*[:：]?\s*(\d+)',
        r'信度\s*[:：]?\s*(\d+)',
        r'信心水平\s*[:：]?\s*(\d+)',
        r'信心度\s*[:：]?\s*(\d+)',
        r'信心评分\s*[:：]?\s*(\d+)'
    ]
    for pattern in patterns:
        match = re.search(pattern, notes, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return 0


def analyze_symbol(cfg, symbol):
    logger.info(f"正在分析 {symbol}/USDT（周期 {cfg['timeframe']}）...")

    current_ohlcv = get_ohlcv_usdm(cfg, symbol, limit=48)
    if not current_ohlcv or len(current_ohlcv) < 10:
        logger.warning(f"{symbol} 当前周期K线数据不足")
        return None

    df_current = pd.DataFrame(current_ohlcv,
                              columns=["timestamp", "open", "high", "low", "close", "volume"])
    df_current["timestamp"] = pd.to_datetime(df_current["timestamp"], unit="ms")
    df_current = df_current.iloc[::-1].reset_index(drop=True)
    current_kline_md = df_current.to_markdown(index=False)


    # 1h
    ohlcv_1h = get_ohlcv_usdm(cfg, symbol, timeframe='1h', limit=48)
    if not ohlcv_1h or len(ohlcv_1h) < 10:
        kline_1h_md = "1h 数据不足"
    else:
        df_1h = pd.DataFrame(ohlcv_1h, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df_1h["timestamp"] = pd.to_datetime(df_1h["timestamp"], unit="ms")
        df_1h = df_1h.iloc[::-1].reset_index(drop=True)
        kline_1h_md = df_1h.to_markdown(index=False)

    # 4h
    ohlcv_4h = get_ohlcv_usdm(cfg, symbol, timeframe='4h', limit=24)
    if not ohlcv_4h or len(ohlcv_4h) < 10:
        kline_4h_md = "4h 数据不足"
    else:
        df_4h = pd.DataFrame(ohlcv_4h, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df_4h["timestamp"] = pd.to_datetime(df_4h["timestamp"], unit="ms")
        df_4h = df_4h.iloc[::-1].reset_index(drop=True)
        kline_4h_md = df_4h.to_markdown(index=False)

    # 距上次平仓K线数
    bars_since_last_close = "首次交易"
    if last_trade.get('last_close_timestamp'):
        try:
            tf_min = {'1m': 1, '5m': 5, '15m': 15, '1h': 60, '4h': 240, '1d': 1440}.get(cfg['timeframe'], 15)
            latest_ts = df_current.iloc[0]['timestamp'].timestamp() * 1000
            diff_ms = latest_ts - last_trade['last_close_timestamp']
            bars_since_last_close = int(diff_ms / (tf_min * 60 * 1000))
            bars_since_last_close = max(bars_since_last_close, 1)
        except:
            pass

    real_consecutive_losses = count_consecutive_losses()
    consecutive_losses = max(real_consecutive_losses, 3)
    whipsaw_alert = True
    recent_trades_text = get_recent_trades_summary()

    prev_symbol = last_trade.get('symbol', 'None') or 'None'
    prev_result = last_trade.get('result', '').upper() or 'NONE'
    prev_bias = last_trade.get('bias', '').upper() or 'NONE'
    prev_entry = last_trade.get('entry_price', 0)
    last_ai_notes = last_trade.get('last_ai_notes', "No previous AI decision logic available")
    no_signal_count = last_trade.get('no_signal_count', 0)

    same_direction_cooldown = ""
    if prev_result == 'LOSS' and isinstance(bars_since_last_close, int) and bars_since_last_close <= 2:
        same_direction_cooldown = (
            f"\n---\n"
            f"## SAME-DIRECTION COOLDOWN\n"
            f"Last trade was {prev_bias} that hit stop-loss {bars_since_last_close} candle(s) ago.\n"
            f"- Do NOT re-enter {prev_bias} unless price reclaims key structure + momentum\n"
            f"- Prefer NO_TRADE over immediate re-entry\n"
        )

    min_rr_num = 2.0 if count_consecutive_losses() >= 3 else 1.5
    min_rr = "1:2.0" if whipsaw_alert else "1:1.5"

    whipsaw_section = ""
    if whipsaw_alert:
        whipsaw_section = (
            f"\n---\n"
            f"## WHIPSAW ALERT — {consecutive_losses} consecutive losses\n"
            f"1. Minimum R:R raised to {min_rr}\n"
            f"2. Require at least 2 higher-timeframe confirmations\n"
            f"3. Reduce confidence by 15 points\n"
            f"4. Do NOT flip direction unless 1H+ shows clear structural break\n"
        )

    relaxed_mode_section = ""
    if no_signal_count >= 8:
        relaxed_mode_section = (
            f"\n---\n"
            f"## RELAXED MODE — {no_signal_count} consecutive NO_TRADE cycles\n"
            f"You have been returning NO_TRADE for {no_signal_count} consecutive cycles.\n"
            f"This suggests your criteria may be too strict for current market conditions.\n"
            f"- Lower your confidence threshold by 10 points\n"
            f"- Accept TRANSITION markets if 15M shows clear directional structure\n"
            f"- If 4H/1H conflict but 15M has BOS + volume confirmation, you MAY enter\n"
            f"- You are NOT forced to trade, but re-evaluate with fresh eyes\n"
        )

    prompt = f"""You are a **professional quantitative cryptocurrency trading analyst**, specializing in **multi-timeframe trend trading** with **Smart Money Concepts (SMC)**.

Your task: determine if the current market provides a **high-probability trading opportunity**, and generate a **clear, structured trading plan**.

CRITICAL — HONESTY OVER ACTIVITY:
- You are NOT required to find a trade every period
- If market is genuinely choppy or unclear, return NO_TRADE
- But do NOT be excessively cautious — if structure and momentum align, TAKE the trade
- A RANGING market at range boundaries IS a valid setup (fade the range)
- A TRANSITION market with 15M BOS confirmation IS a valid setup
{whipsaw_section}
{same_direction_cooldown}
{relaxed_mode_section}
---

## STEP 1: Multi-Timeframe Analysis (Top-Down)

You are given THREE timeframes of K-line data. Analyze top-down:

### 4H (Macro Context)
- Determine dominant trend direction (up/down/sideways)
- Identify key structural levels (swing highs/lows)
- Assess trend health (momentum, volume, EMA alignment)
- Output your assessment as a brief paragraph in Chinese

### 1H (Swing Context)  
- Identify current swing structure within the 4H trend
- Determine if price is in impulse, correction, or consolidation
- Find key support/resistance zones and the current swing range
- Output your assessment as a brief paragraph in Chinese

### 15M (Entry Timing)
- Look for precise entry signals aligned with higher timeframe bias
- Identify BOS (Break of Structure), CHoCH (Change of Character)
- Find Order Blocks (OB), Fair Value Gaps (FVG), liquidity sweeps
- Output your assessment as a brief paragraph in Chinese

---

## STEP 2: Market Type Classification

Based on your multi-TF analysis, classify the market:

**TRENDING** — Clear directional movement with aligned timeframes
- 4H and 1H trends aligned
- Price making HH/HL (uptrend) or LH/LL (downtrend)
- Action: Trade WITH the trend on 15M pullbacks

**RANGING** — Price oscillating between clear support and resistance
- 1H shows no directional bias, price bouncing between levels
- EMA20 and EMA50 intertwined, RSI 40-60
- Action: ONLY trade at range boundaries with reversal confirmation, OR return NO_TRADE if price is mid-range

**TRANSITION** — Market shifting between states
- Mixed signals across timeframes
- Recent structure break but no follow-through
- Action: Wait for 15M BOS + volume confirmation, or return NO_TRADE

---

## STEP 3: Trend Exhaustion Scoring

Calculate exhaustion score to detect dying trends:

**HARD signals (1.0 point each):**
- RSI divergence on 1H or higher (price new high/low, RSI fails to confirm)
- 3+ failed breakout attempts at same level
- Volume declining on consecutive impulse moves

**SOFT signals (0.5 points each):**
- EMA compression/flattening on 1H
- Increasing wick length on recent candles  
- ATR expansion without price follow-through
- RSI divergence on 15M only (without higher TF confirmation)

**Scoring rules:**
- Score < 2.0: Trend healthy, trade with trend
- Score 2.0-2.9: Trend weakening, tighter stops, reduce confidence by 10
- Score >= 3.0: Trend likely exhausted, do NOT trade in trend direction, wait for reversal confirmation

List each detected HARD and SOFT signal explicitly.

---

## STEP 4: SMC Analysis

Identify and list:
- **Order Blocks (OB)**: Unmitigated bullish/bearish OBs with price zones
- **Fair Value Gaps (FVG)**: Unfilled gaps with price zones
- **Liquidity**: Key liquidity pools (recent highs/lows, equal highs/lows)

---

## STEP 5: Entry Decision Logic

### For TRENDING markets:
1. Confirm 4H + 1H trend alignment
2. Wait for 15M pullback to support/resistance or OB/FVG zone
3. Entry on 15M BOS or momentum candle in trend direction
4. Stop loss below/above recent swing or OB
5. Take profit at next structural level or measured move

### For RANGING markets:
1. Identify clear range boundaries on 1H
2. ONLY enter at range boundary (within 20% of range edge)
3. Reversal confirmation required (pin bar, engulfing, volume spike)
4. Stop loss beyond range boundary
5. Take profit at opposite range boundary (or 60-70% of range)
6. If price is in middle of range → NO_TRADE

### For TRANSITION markets:
1. Wait for 15M to show clear BOS with volume confirmation
2. If 15M aligns with one higher TF direction → enter cautiously
3. If all TFs conflict → NO_TRADE

### Direction Change (Reversal) Rules:
To flip direction from previous trade, require at least 3 of 4:
1. 1H shows structural break (BOS in new direction)
2. 15M shows BOS + successful retest
3. Volume increases on the new direction move
4. Price does NOT quickly reverse back through the break level

---

## STEP 6: Comprehensive Assessment

Provide a synthesis including:
- **Alignment**: aligned / partial_conflict / full_conflict
- **Phase**: early / mid / late / transition
- **Pullback**: none / shallow / deep
- **Exhaustion**: total score with breakdown (H:x S:y)
- **Flip**: whether direction change from last trade

---

## STEP 7: Risk Management

1. Include 0.1% trading fee in all calculations
2. Minimum risk/reward ratio: {min_rr} (current requirement)
3. Single take-profit: Close 100% of position at TP
4. Stop loss must be based on structure (below/above key level), NOT arbitrary
5. Maximum stop loss distance: 1.5% from entry for 15m timeframe

---

## AGGRESSIVE BREAKOUT RULE
If CODE-DETECTED VOLUME BREAKOUT shows 3/3 signals:
- You MAY enter immediately without waiting for pullback
- You MAY treat market as TRENDING even if prior was RANGING/TRANSITION
- Entry can be at current price (market order)
- Stop-loss just below breakout candle low (long) or above high (short)
- This overrides RANGING/TRANSITION classification

---

## Previous Position Context

- Symbol: {prev_symbol}
- Result: {prev_result}
- Direction: {prev_bias}
- Entry Price: {prev_entry:.6f}
- Bars since last close: {bars_since_last_close}
- Last AI reasoning: {last_ai_notes[:500] if isinstance(last_ai_notes, str) else 'N/A'}

### Recent Trade History:
{recent_trades_text}

Analyze how the last trade ended. If it was a LOSS:
- Was the thesis wrong (trend reversed) or just bad timing (right direction, bad entry)?
- If same thesis is still valid, you MAY re-enter with better entry
- If thesis was wrong, do NOT re-enter same direction without new confirmation

---

## K-Line Data

### 4H K-Lines (24 candles, newest first):
{kline_4h_md}

### 1H K-Lines (48 candles, newest first):
{kline_1h_md}

### 15M K-Lines (48 candles, newest first):
{current_kline_md}

---

## Output Format

You MUST output ONLY valid JSON with this EXACT structure (no markdown, no commentary):

{{
  "status": "OK" or "NO_TRADE",
  "symbol": "{symbol.upper()}",
  "timeframe": "{cfg['timeframe']}",
  "market_type": "TRENDING / RANGING / TRANSITION",
  "can_enter": true or false,
  "confidence": integer 1-100,
  "trend_stage": "early / mid / late",
  "exhaustion_score": float,
  "direction_change": true or false,
  "layered_analysis": {{
    "4h_trend": "up / down / sideways",
    "4h_assessment": "Chinese text: macro assessment of 4H trend, key levels, momentum",
    "1h_trend": "up / down / sideways",
    "1h_range": "low-high (e.g. 1943.4-2000.98)",
    "1h_assessment": "Chinese text: swing structure, S/R zones, trend health",
    "15m_trend": "up / down / sideways",
    "15m_structure": "BOS / CHoCH / range / breakout",
    "15m_assessment": "Chinese text: entry signals, OB/FVG/liquidity analysis"
  }},
  "smc": {{
    "order_blocks": ["price zone description (Chinese)"],
    "fair_value_gaps": ["price zone description (Chinese)"],
    "liquidity": ["level description (Chinese)"]
  }},
  "exhaustion_detail": {{
    "hard_signals": ["signal description (Chinese)"],
    "soft_signals": ["signal description (Chinese)"],
    "hard_count": integer,
    "soft_count": integer
  }},
  "synthesis": {{
    "alignment": "aligned / partial_conflict / full_conflict",
    "phase": "early / mid / late / transition",
    "pullback": "none / shallow / deep",
    "flip": true or false
  }},
  "plan": {{
    "bias": "long or short",
    "entry_type": "market or limit",
    "entry_price": number,
    "stop_loss": number,
    "take_profit": number,
    "risk_reward": number
  }},
  "key_levels": {{
    "support": [number, number],
    "resistance": [number, number]
  }},
  "risks": ["Chinese risk factor 1", "Chinese risk factor 2"],
  "decision_logic": "Chinese text: Complete structured reasoning including: 1) Multi-TF analysis summary 2) SMC signal assessment 3) Market type justification 4) Previous trade review 5) Final recommendation with confidence"
}}

RULES for JSON output:
- If can_enter is false, set status to "NO_TRADE" and plan values to 0
- If can_enter is true, ALL plan fields must have valid non-zero values
- confidence must be integer 1-100
- exhaustion_score must be float
- All Chinese text fields MUST be in Chinese
- DO NOT wrap in markdown code blocks, output raw JSON only
- layered_analysis, smc, exhaustion_detail, synthesis are REQUIRED fields"""


    payload = {
        "model": cfg['deepseek_model'],
        "messages": [
            {"role": "system",
             "content": "You are a crypto quantitative analyst. Analyze multi-timeframe K-line data and return ONLY valid JSON. "
                        "Be decisive: if structure and momentum align, generate a trade signal. "
                        "Do not be excessively cautious. All notes and assessments must be in Chinese. "
                        "You MUST include layered_analysis, smc, exhaustion_detail, and synthesis fields in your JSON output."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.3,
        "max_tokens": 4000
    }

    headers = {"Authorization": f"Bearer {cfg['deepseek_key']}", "Content-Type": "application/json"}
    proxies = {"http": f"http://{cfg['proxy_host']}:{cfg['proxy_port']}",
               "https": f"http://{cfg['proxy_host']}:{cfg['proxy_port']}"} if cfg['use_proxy'] else None

    try:
        resp = requests.post(DEEPSEEK_API_URL, headers=headers, json=payload, proxies=proxies, timeout=90)
        if resp.status_code != 200:
            logger.warning(f"{symbol} AI 调用失败: {resp.status_code}")
            return None
        ai_text = resp.json()["choices"][0]["message"]["content"].strip()
        parsed = extract_json_block(ai_text)
        if not parsed:
            logger.warning(f"{symbol} AI 返回无法解析为JSON")
            return None

        # 置信度提取
        confidence = parsed.get('confidence', 0)
        if not confidence:
            confidence = get_confidence(parsed.get('decision_logic', '') or parsed.get('notes', ''))
        parsed['_confidence'] = confidence
        parsed['_symbol'] = symbol
        market_type = parsed.get('market_type', 'UNKNOWN')
        trend_stage = parsed.get('trend_stage', 'unknown')
        exhaustion_score = parsed.get('exhaustion_score', 0)
        direction_change = parsed.get('direction_change', False)
        can_enter = parsed.get('can_enter', False)

        logger.info(f"{symbol} === 分层分析结果 ===")
        logger.info(f"  市场类型: {market_type}")

        # 4H分析
        la = parsed.get('layered_analysis', {})
        if la:
            h4_trend = la.get('4h_trend', 'unknown')
            h4_assess = la.get('4h_assessment', '')
            logger.info(f"  4H: {h4_trend} | {h4_assess}")

            h1_trend = la.get('1h_trend', 'unknown')
            h1_range = la.get('1h_range', '')
            h1_assess = la.get('1h_assessment', '')
            range_str = f" | 波段 {h1_range}" if h1_range else ""
            logger.info(f"  1H: {h1_trend}{range_str} | {h1_assess}")

            m15_trend = la.get('15m_trend', 'unknown')
            m15_struct = la.get('15m_structure', '')
            m15_assess = la.get('15m_assessment', '')
            struct_str = f" | 结构: {m15_struct}" if m15_struct else ""
            logger.info(f"  15M: {m15_trend}{struct_str} | {m15_assess}")
        else:
            trend = parsed.get('trend', 'unknown')
            logger.info(f"  趋势: {trend}")

        # SMC分析
        smc = parsed.get('smc', {})
        if smc:
            obs = smc.get('order_blocks', [])
            fvgs = smc.get('fair_value_gaps', [])
            liqs = smc.get('liquidity', [])
            if obs:
                logger.info(f"  SMC OB: {obs}")
            if fvgs:
                logger.info(f"  SMC FVG: {fvgs}")
            if liqs:
                logger.info(f"  SMC Liquidity: {liqs}")

        # 综合评估
        syn = parsed.get('synthesis', {})
        if syn:
            alignment = syn.get('alignment', 'unknown')
            phase = syn.get('phase', 'unknown')
            pullback = syn.get('pullback', 'none')
            flip = syn.get('flip', False)

            # 疲劳分详情
            exd = parsed.get('exhaustion_detail', {})
            hard_count = exd.get('hard_count', 0) if exd else 0
            soft_count = exd.get('soft_count', 0) if exd else 0

            logger.info(
                f"  综合: 对齐={alignment} | 置信度={confidence}% | "
                f"阶段={phase} | 回调={pullback} | "
                f"疲劳={exhaustion_score}(H:{hard_count} S:{soft_count}) | "
                f"翻转={'是' if flip else '否'}"
            )
        else:
            logger.info(
                f"  综合: 置信度={confidence}% | 阶段={trend_stage} | "
                f"疲劳={exhaustion_score} | 翻转={'是' if direction_change else '否'}"
            )

        # 信号
        exd = parsed.get('exhaustion_detail', {})
        if exd:
            hard_signals = exd.get('hard_signals', [])
            soft_signals = exd.get('soft_signals', [])
            if hard_signals:
                logger.info(f"  HARD: {', '.join(hard_signals)}")
            if soft_signals:
                logger.info(f"  SOFT: {', '.join(soft_signals)}")

        # --- 决策逻辑 ---
        decision = parsed.get('decision_logic', '')
        if decision:
            # 截断过长的决策逻辑，但保留核心内容
            if len(decision) > 800:
                logger.info(f"  决策: {decision[:800]}...")
            else:
                logger.info(f"  决策: {decision}")
        else:
            # 兼容旧格式的notes字段
            notes = parsed.get('notes', '')
            if notes:
                if len(notes) > 800:
                    logger.info(f"  决策: {notes[:800]}...")
                else:
                    logger.info(f"  决策: {notes}")

        # --- 入场计划 ---
        if can_enter and parsed.get('plan'):
            plan = parsed['plan']
            logger.info(
                f"  入场计划: {plan.get('bias', '?').upper()} | "
                f"类型: {plan.get('entry_type', '?')} | "
                f"入场: {plan.get('entry_price', 0):.2f} | "
                f"止损: {plan.get('stop_loss', 0):.2f} | "
                f"止盈: {plan.get('take_profit', 0):.2f} | "
                f"R:R: {plan.get('risk_reward', 0):.2f}"
            )

        # --- 风险提示 ---
        risks = parsed.get('risks', [])
        if risks and isinstance(risks, list):
            logger.info(f"  风险: {'; '.join(risks[:3])}")

        return parsed

    except Exception as e:
        logger.warning(f"{symbol} AI 分析异常: {e}")
        return None


# ==================== 执行计划 ====================
def cancel_all_orders(exchange, symbol):
    try:
        orders = safe_request(exchange.fetch_open_orders, f"{symbol}/USDT", max_retries=3)
        if not orders: return
        for order in orders:
            safe_request(exchange.cancel_order, order['id'], f"{symbol}/USDT", max_retries=3)
        logger.info(f"{symbol} 已撤销所有挂单")
    except Exception as e:
        logger.warning(f"{symbol} 撤销挂单失败: {e}")


def execute_plan(exchange, cfg, ai_plan):
    global last_balance, last_trade
    symbol = ai_plan['_symbol']
    plan = ai_plan["plan"]
    bias = plan["bias"]
    ai_entry_price = plan.get("entry_price") or 0
    entry_type = plan.get("entry_type", "market").lower()

    ticker = safe_request(exchange.fetch_ticker, f"{symbol}/USDT")
    if not ticker:
        logger.warning(f"{symbol} 获取最新价失败，跳过本次信号")
        return False
    current_price = ticker['last']

    if ai_entry_price > 0:
        deviation = abs(current_price - ai_entry_price) / current_price
    else:
        deviation = 999

    MAX_DEV = cfg['max_entry_deviation']

    use_market = False
    if entry_type == "market":
        logger.info(f"{symbol} AI明确要求市价开仓 → 直接执行")
        use_market = True
    elif entry_type == "limit" and deviation <= MAX_DEV:
        logger.info(f"{symbol} AI建议限价 {ai_entry_price:.4f}，当前价 {current_price:.4f}，"
                    f"偏差 {deviation * 100:.2f}% ≤ {MAX_DEV * 100:.1f}% → 智能转为市价追单")
        use_market = True
    else:
        logger.info(f"{symbol} AI建议限价 {ai_entry_price:.4f}，当前价 {current_price:.4f}，"
                    f"偏差 {deviation * 100:.2f}% > {MAX_DEV * 100:.1f}% → 跳过本次信号")
        return False

    side = 'buy' if bias == 'long' else 'sell'
    stop_loss = plan.get("stop_loss")

    # 🔧 FIX: 兼容新旧两种 JSON 格式读取 TP
    tp_price = plan.get("take_profit")  # 新格式：单一止盈
    if not tp_price:
        # 兼容旧格式 take_profits 数组
        tps = plan.get("take_profits", [])
        if tps and len(tps) > 0:
            tp_price = tps[0].get("price")
    if not tp_price:
        logger.error(f"{symbol} 无法获取止盈价格，跳过")
        return False

    # 🔧 FIX: 执行前再次校验真实盈亏比
    real_sl = abs(current_price - stop_loss)
    real_tp = abs(tp_price - current_price)
    if real_sl > 0:
        real_rr = real_tp / real_sl
    else:
        real_rr = 0

    min_rr_num = 2.0 if count_consecutive_losses() >= 3 else 1.5
    if real_rr < 1.2:  # 绝对底线
        logger.warning(
            f"{symbol} 执行前盈亏比校验失败: 当前价={current_price:.2f} "
            f"SL={stop_loss:.2f}({real_sl:.2f}) TP={tp_price:.2f}({real_tp:.2f}) "
            f"R:R={real_rr:.2f} < 1.2，放弃"
        )
        return False

    try:
        exchange.fapiPrivatePostLeverage({'symbol': symbol + 'USDT', 'leverage': cfg['leverage']})
    except Exception as e:
        logger.warning(f"{symbol} 杠杆设置失败（可能已设置）: {e}")

    market_key = cfg['market_keys'][symbol]
    market = cfg['markets'][market_key]
    min_qty = market['limits']['amount']['min']
    min_notional = market['limits']['cost']['min'] or 5

    qty = max(cfg['position_usd'] / current_price, min_qty)
    qty = float(exchange.amount_to_precision(market_key, qty))

    if qty * current_price < min_notional:
        logger.warning(f"{symbol} 名义价值太小（{qty * current_price:.2f} USDT），跳过")
        return False

    trend_stage = ai_plan.get('trend_stage', 'unknown')
    direction_change = ai_plan.get('direction_change', False)
    exhaustion_score = ai_plan.get('exhaustion_score', 0)
    logger.info(
        f"{symbol} 智能开仓确认 → 市价执行 | 方向: {bias.upper()} | "
        f"趋势阶段: {trend_stage} | 疲劳分: {exhaustion_score} | "
        f"翻转: {'是' if direction_change else '否'} | "
        f"目标止盈: {tp_price:.4f} | 止损: {stop_loss:.4f} | "
        f"真实R:R: {real_rr:.2f}"
    )

    order = safe_request(exchange.create_order,
                         symbol=f"{symbol}/USDT",
                         type='market',
                         side=side,
                         amount=qty)
    if not order:
        logger.error(f"{symbol} 开仓失败")
        return False
    actual_avg_price = float(order.get('average') or current_price)
    logger.info(f"{symbol} 开仓成功 | 均价 {actual_avg_price:.6f} | 数量 {qty:.6f}")

    last_trade['no_signal_count'] = 0
    logger.info(f"{symbol} 开单成功，防死循环计数清零")

    time.sleep(2)

    # ====== 止损单 ======
    sl_side = 'sell' if side == 'buy' else 'buy'
    sl_order = exchange.create_order(
        symbol=f"{symbol}/USDT",
        type='STOP_MARKET',
        side=sl_side,
        amount=qty,
        params={
            'stopPrice': stop_loss,
            'closePosition': True,
            'workingType': 'MARK_PRICE',
            'priceProtect': True
        }
    )
    if not sl_order:
        logger.error(f"{symbol} 止损单创建失败，强制平仓并跳过")
        safe_request(exchange.create_order, symbol=f"{symbol}/USDT", type='market', side=sl_side, amount=qty)
        return False

    # ====== 单一止盈单（100% 平仓）======
    tp_side = 'sell' if side == 'buy' else 'buy'
    tp_order = exchange.create_order(
        symbol=f"{symbol}/USDT",
        type='TAKE_PROFIT_MARKET',
        side=tp_side,
        amount=qty,
        params={
            'stopPrice': tp_price,
            'closePosition': True,
            'workingType': 'MARK_PRICE',
            'priceProtect': True
        }
    )
    if not tp_order:
        logger.error(f"{symbol} 止盈单创建失败，保留止损单继续监控")
    else:
        logger.info(f"{symbol} 单一止盈挂单成功 | 触发价 {tp_price:.6f} | 平仓 100%")

    # ====== 持仓监控 ======
    start_time = time.time()
    while True:
        try:
            if time.time() - start_time > 144000:
                logger.warning(f"{symbol} 监控超时（4小时），强制市价平仓")
                safe_request(exchange.create_order, symbol=f"{symbol}/USDT", type='market', side=sl_side, amount=qty)
                if sl_order:
                    cancel_algo_order(exchange, sl_order['id'], f"{symbol}/USDT")
                if tp_order:
                    cancel_algo_order(exchange, tp_order['id'], f"{symbol}/USDT")
                break

            pos = safe_request(exchange.fetch_positions, [f"{symbol}/USDT"])
            contracts = float(pos[0].get('contracts', 0)) if pos and len(pos) > 0 else 0

            if contracts <= 0.000001:
                current_total, _ = get_balance(exchange)
                profit = current_total - last_balance if last_balance else 0
                result = "profit" if profit > 0 else "loss"

                current_ai_notes = ai_plan.get("notes", "No notes provided by AI")
                if isinstance(current_ai_notes, str):
                    current_ai_notes = re.sub(r'\n+', ' | ', current_ai_notes).strip()
                    if len(current_ai_notes) > 1200:
                        current_ai_notes = current_ai_notes[:1200] + " [truncated]"
                else:
                    current_ai_notes = "Notes format error or missing"

                last_trade.update({
                    'symbol': symbol.upper(),
                    'result': result,
                    'bias': bias,
                    'entry_price': actual_avg_price,
                    'last_ai_notes': current_ai_notes,
                    'last_close_timestamp': int(time.time() * 1000)
                })

                # 记录到近期交易历史
                record_trade_result(symbol, bias, result, profit)
                consecutive = count_consecutive_losses()

                logger.info("=" * 60)
                logger.info(f"{symbol} 仓位已关闭 | 盈亏 {profit:+.6f} USDT ({result.upper()})")
                logger.info(f"  连续亏损: {consecutive} 单 | "
                            f"Whipsaw保护: {'已触发' if consecutive >= 3 else '正常'}")
                logger.info(">>> 平仓后立即恢复扫描 <<<")
                logger.info("=" * 60)

                log_trade(symbol, bias, actual_avg_price, 0, qty, profit)
                last_balance = current_total

                # 清理残留订单
                cancel_all_orders(exchange, symbol)

                # 冷却期：只在 4+ 连亏时触发
                if consecutive >= 4:
                    tf_seconds = {'1m': 60, '5m': 300, '15m': 900, '1h': 3600, '4h': 14400, '1d': 86400}
                    cooldown = tf_seconds.get(cfg['timeframe'], 900) // 2
                    logger.warning(
                        f"连续 {consecutive} 次止损，冷却 {cooldown}s（半根K线）"
                    )
                    time.sleep(cooldown)

                return True

            time.sleep(2)
        except Exception as e:
            logger.warning(f"{symbol} 监控异常: {e}")
            logger.warning(traceback.format_exc())
            time.sleep(5)

    return False


def main():
    global last_balance, TOTAL_PROFIT
    init_csv()
    cfg = load_config()
    if not confirm_start(cfg):
        return

    exchange = build_exchange(cfg)
    total, _ = get_balance(exchange)
    last_balance = total
    logger.info(f"程序启动，初始余额记录: {total:.4f} USDT")

    # 加载历史交易记录
    load_trade_history_from_csv()
    consecutive = count_consecutive_losses()
    if recent_trade_history:
        logger.info(f"从历史记录恢复：当前连续亏损 {consecutive} 单")
        # 恢复上次交易上下文
        last_rec = recent_trade_history[-1]
        if last_rec.get('symbol') and last_rec.get('bias'):
            last_trade['symbol'] = last_rec['symbol']
            last_trade['bias'] = last_rec['bias']
            last_trade['result'] = last_rec['result']
            logger.info(f"恢复上次交易上下文: {last_rec['symbol']} {last_rec['bias'].upper()} → {last_rec['result'].upper()}")

    logger.info("正在加载市场信息...")
    markets = safe_request(exchange.load_markets, reload=True, max_retries=5)
    if not markets:
        logger.error("市场加载失败，程序退出")
        sys.exit(1)
    cfg['markets'] = markets

    cfg['market_keys'] = {}
    for symbol in cfg['crypto_list']:
        key = f"{symbol}/USDT:USDT"
        if key in markets:
            cfg['market_keys'][symbol] = key
            continue
        key2 = f"{symbol}USDT"
        if key2 in markets:
            cfg['market_keys'][symbol] = key2
            continue
        logger.warning(f"{symbol} 未找到 USDT 永续合约，移除")
        cfg['crypto_list'].remove(symbol)

    if not cfg['crypto_list']:
        logger.error("无有效期货交易对")
        sys.exit(1)

    last_reload = time.time()

    # ==================== 精准定时：K线结束前10秒才分析 ====================
    def get_next_analysis_time(cfg):
        from datetime import datetime, timedelta
        timeframe = cfg['timeframe']
        tf_minutes = {'1m': 1, '5m': 5, '15m': 15, '1h': 60, '4h': 240, '1d': 1440}.get(timeframe, 15)
        now = datetime.now()
        minutes_since_midnight = now.hour * 60 + now.minute
        current_candle_start = (minutes_since_midnight // tf_minutes) * tf_minutes
        next_candle_start = current_candle_start + tf_minutes
        candle_end = datetime(now.year, now.month, now.day, 0, 0) + timedelta(minutes=next_candle_start)
        analysis_time = candle_end - timedelta(seconds=10)
        if analysis_time <= now:
            analysis_time = candle_end + timedelta(minutes=tf_minutes) - timedelta(seconds=10)
        return analysis_time.timestamp()

    # ==================== 固定置信度门槛（始终保护模式）====================
    # v4.9.21: 始终使用3连亏保护的置信度门槛65%
    MIN_CONFIDENCE_THRESHOLD = 65

    while True:
        try:
            # === 美股/周末避险 ===
            if should_skip_trading(cfg):
                time.sleep(60)
                continue

            # === 精准等待：K线结束前10秒 ===
            next_ts = get_next_analysis_time(cfg)
            sleep_sec = max(next_ts - time.time(), 0)
            if sleep_sec > 0:
                next_str = datetime.fromtimestamp(next_ts).strftime('%H:%M:%S')
                consecutive = count_consecutive_losses()
                no_sig = last_trade.get('no_signal_count', 0)

                # 构建等待日志
                wait_msg = f"等待下一根K线分析... 还剩 {sleep_sec:.1f}s (将于 {next_str} 开始)"
                # 始终显示保护状态
                wait_msg += f" |连续亏损保护中({consecutive}连亏)"
                if no_sig >= 5:
                    wait_msg += f" | 连续{no_sig}次无信号"
                logger.info(wait_msg)
                time.sleep(sleep_sec)

            logger.info(f"开始分析周期: {cfg['timeframe']} | 当前时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

            # === 每日重载市场信息 ===
            if time.time() - last_reload > 86400:
                markets = safe_request(exchange.load_markets, reload=True, max_retries=5)
                if markets:
                    cfg['markets'] = markets
                    last_reload = time.time()

            # === 检查持仓上限 ===
            positions = safe_request(exchange.fetch_positions, max_retries=5) or []
            open_symbols = [p['symbol'].replace('USDT', '') for p in positions if float(p.get('contracts', 0)) > 0]
            if len(open_symbols) >= cfg['max_open_positions']:
                logger.info(f"持仓已达上限 ({len(open_symbols)}/{cfg['max_open_positions']})，等待平仓...")
                time.sleep(cfg['loop_seconds'])
                continue

            # === 始终显示连续亏损保护提醒 ===
            consecutive = count_consecutive_losses()
            logger.info(f"连续亏损提醒（{consecutive}连亏）：置信度门槛 {MIN_CONFIDENCE_THRESHOLD}%")

            # === 扫描所有币种 ===
            plans = []
            for symbol in cfg['crypto_list']:
                if symbol in open_symbols:
                    continue
                plan = analyze_symbol(cfg, symbol)
                if plan and plan.get("status") == "OK" and plan.get("can_enter"):
                    confidence = plan.get('_confidence', 0)

                    # 使用固定的保护门槛
                    if confidence >= MIN_CONFIDENCE_THRESHOLD:
                        plans.append(plan)
                    else:
                        logger.info(f"{symbol} 置信度 {confidence}% < {MIN_CONFIDENCE_THRESHOLD}%，跳过")
                elif plan and (plan.get("status") == "NO_TRADE" or not plan.get("can_enter")):
                    # 累计无信号计数
                    last_trade['no_signal_count'] = last_trade.get('no_signal_count', 0) + 1
                    no_sig = last_trade['no_signal_count']
                    logger.info(f"{symbol} 无信号，累计 {no_sig}")

            if not plans:
                logger.info("本轮无满足开仓条件的信号，等待下一根K线...")
                continue

            # === 选择最高置信度信号 ===
            plans.sort(key=lambda x: x.get('_confidence', 0), reverse=True)
            best_plan = plans[0]
            best_symbol = best_plan['_symbol']
            best_conf = best_plan['_confidence']
            trend_stage = best_plan.get('trend_stage', 'unknown')
            exhaustion_score = best_plan.get('exhaustion_score', 0)
            direction = best_plan.get('plan', {}).get('bias', '?')

            logger.info(
                f"选择最高置信度信号: {best_symbol} | 置信度: {best_conf}% | "
                f"趋势阶段: {trend_stage} | 疲劳分: {exhaustion_score} | 方向: {direction}"
            )

            # === 执行交易 ===
            success = execute_plan(exchange, cfg, best_plan)
            if not success:
                logger.warning("交易执行失败，等待下一轮")
                continue

            continue

        except KeyboardInterrupt:
            logger.info("程序已手动终止")
            break
        except Exception as e:
            logger.error(f"主循环异常: {e}")
            logger.error(traceback.format_exc())
            time.sleep(10)


if __name__ == "__main__":
    last_loss_timestamp = None
    main()