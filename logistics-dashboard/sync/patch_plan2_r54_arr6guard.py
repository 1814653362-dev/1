# -*- coding: utf-8 -*-
"""patch_plan2_arr6_guard.py —— 修 logistics 页 plan2「SPU 库存预测」全哑（r54）

故障（2026-12-14 实测，浏览器 console 原文）：
  ReferenceError: addDaysStr is not defined
    at arr6NoLate (index.html:7540:7)
    at render     (index.html:8838:19)
    at HTMLDivElement.<anonymous> (index.html:9115:9)   ← 点店铺胶囊
    at drawChart  (index.html:8101:17)
    at refit (...)

根因：r53 ④ 新增的 arr6NoLate() 写在 plan2 作用域里，却引用了只存在于「时效模块」（另一段 IIFE）
的四个标识符：addDaysStr / landDays / DEPARTURE_DELAY / __tmPushPast。那层只把 __landDays、
__landDelay 挂到 window，没挂 __tmPushPast，也没有 addDaysStr。于是：
  · 点店铺胶囊 → render() → arr6NoLate() 第一行就抛 → 胶囊 on 态与图表都不刷新（看着「没反应」）
  · 搜索建议本身能出，但选中后走 render() 同样抛 → 看着也「没反应」
  · 默认店铺仍画出安全线/发运日，是抛错前已经画过的上一帧

修法（不 try 包 render、不吞错）：
  A) 时效模块把 __tmPushPast 也挂到 window（与 __landDays / __landDelay 同一处、同一写法）
  B) plan2 的 arr6NoLate 改用「本作用域自带的日期函数 + window 上的时效参数」，
     并对缺失/非法数据按「这条不进口径」（continue）兜底，绝不抛：
       发货日非法        -> continue（原逻辑本就跳过 !mm.ship）
       时效参数没挂上    -> 用页面默认值 40 / 15（与 r53 原写死的默认一致）
       逾期推后函数没挂上-> 按未逾期处理（不抛）

幂等：MARK 已存在即跳过并退出 0，字节不变。
锚点缺失：打印 MISS 并退出 0（不打断夜链）。
"""
import io, os, sys

IDX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "shandi-v5", "index.html")
MARK = "r54 arr6NoLate 作用域兜底"

OLD_CALL = '      raw = addDaysStr(mm.ship, (landDays[mm.region] || 40) + DEPARTURE_DELAY);'
OLD_LATE = '      if (__tmPushPast(raw) !== raw) continue;              /* 逾期票：剔除 */'
NEW_BLOCK = (
    '      /* ' + MARK + '：只用本作用域的 parseYmd/ymd/addDays + window 上的时效参数；缺数据就跳过，不抛 */\r\n'
    '      var __sh = parseYmd(mm.ship);\r\n'
    '      if (!__sh) continue;\r\n'
    '      raw = ymd(addDays(__sh, ((window.__landDays || {})[mm.region] || 40) + ((typeof window.__landDelay === "number") ? window.__landDelay : 15)));\r\n'
    '      if (typeof window.__tmPushPast === "function" && window.__tmPushPast(raw) !== raw) continue;   /* 逾期票：剔除（函数缺失时按未逾期处理） */'
)

OLD_DELAY_EXPOSE = '  try { window.__landDelay = DEPARTURE_DELAY; } catch (_e) {}'
NEW_DELAY_EXPOSE = (
    OLD_DELAY_EXPOSE + '\r\n'
    '  try { window.__tmPushPast = __tmPushPast; } catch (_e) {}   /* ' + MARK + '：plan2 的 arr6NoLate 要用 */'
)


def main():
    raw = io.open(IDX, "r", encoding="utf-8", newline="").read()
    if MARK in raw and "__tmPushPast = __tmPushPast" in raw:
        print("[skip] already patched: " + IDX)
        return 0
    miss = []
    if OLD_CALL not in raw:
        miss.append("OLD_CALL(arr6NoLate addDaysStr 调用)")
    if OLD_LATE not in raw:
        miss.append("OLD_LATE(__tmPushPast 逾期剔除)")
    if OLD_DELAY_EXPOSE not in raw:
        miss.append("OLD_DELAY_EXPOSE(window.__landDelay 暴露点)")
    if miss:
        print("[MISS] 锚点缺失，未改动：" + "、".join(miss) + " -> " + IDX)
        return 0
    assert raw.count(OLD_CALL) == 1, "OLD_CALL 命中 %d 次" % raw.count(OLD_CALL)
    assert raw.count(OLD_LATE) == 1, "OLD_LATE 命中 %d 次" % raw.count(OLD_LATE)
    assert raw.count(OLD_DELAY_EXPOSE) == 1, "OLD_DELAY_EXPOSE 命中 %d 次" % raw.count(OLD_DELAY_EXPOSE)

    before = len(raw.encode("utf-8"))
    out = raw.replace(OLD_CALL + "\r\n" + OLD_LATE, NEW_BLOCK, 1)
    assert out != raw, "A 段未替换"
    out = out.replace(OLD_DELAY_EXPOSE, NEW_DELAY_EXPOSE, 1)
    assert out != raw, "B 段未替换"
    io.open(IDX, "w", encoding="utf-8", newline="").write(out)
    after = len(out.encode("utf-8"))
    print("[ok] patched %s  %d -> %d bytes (+%d)" % (IDX, before, after, after - before))
    return 0


if __name__ == "__main__":
    sys.exit(main())
