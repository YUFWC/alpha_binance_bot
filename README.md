调用的API：deepseek
​调用的交易所：binance
​调用的代理地址：127.0.0.1:7890
​机器人优势：
​1.可自定义杠杆，仓位金额
​2.可自定义调节prompt逻辑
​3.可自定义读取K线数量(上线500根K线)
​4.可自定义盈亏比
​5.可自定义交易时间段
​6.可自定义交易K线周期
7.可自定义多空仓位逻辑选择
8.可自定义盈亏保护
9.可自定义最低置信度
10.可多币种痛是分析选择
11可自定义价格偏差

配置文件内容
[SYMBOL]
crypto_list = ETH
timeframe = 15m

[TRADE]
position_usd = 1000
leverage = 20
loop_interval = timeframe
max_open_positions = 1
min_confidence = 50
tp_close_pct = 100
max_entry_deviation = 0.002
avoid_us_market = true
us_market_start = 21:25
us_market_end = 5:45

[API]
binance_key = 你的key
binance_secret = 你的secret

[DEEPSEEK]
api_key = 你的deepseek key
model = deepseek-chat

[PROXY]
use_proxy = true
host = 127.0.0.1
port = 7890

下面是运行截图和配置讲解
1.crypto_list 支持但币种分析和多币种分析
  单币种 crypto_list=BTC
  多币种 crypto_list=BTC,ETH,SOL
2.timeframe时间周期 
3.position_usd仓位价值（仓位价值=保证金x杠杆）
4.leverage杠杆
5.max_open_positions最大持仓
6.max_entry_deviation 支持最大滑点
7.avoid_us_market 是否锁定运行时间（每天）
  us_market_start运行开始时间
  us_market_end运行关闭时间
8.binance_key，binance_secret binance的APIkey
9.api_key，model deepseek的key和模型
10 PROXY 代理（中国用户需要配置代理）

运行截图：
<img width="1264" height="479" alt="acce4089554dce105c0bf5bead5b18e3_720" src="https://github.com/user-attachments/assets/27944ca3-c0ca-4734-b7df-192511537acc" />
<img width="1280" height="720" alt="28172a9a4776eb062cbeec41d9fbb13d_720" src="https://github.com/user-attachments/assets/647ed2e5-ada4-457f-bcb7-59b9c4b0c186" />
<img width="1280" height="450" alt="c1d81b8b36e99dad1b76bc86e0be6ce8_720" src="https://github.com/user-attachments/assets/0b2f26f7-c692-4231-a576-afcb3ee13674" />




