/* ---------- 库龄库存报告·共享渲染器（2026-11-04 15:46 版改）
   独立 HTML 报告 与 站点页面模块 共用这一份渲染逻辑（同一份数据 → 同一份画面）
   数据源：window.__AGEREP（build_age_report.py 产出 data/age_report_1shop.json）
   视觉：§6 浅色玻璃浮层 / §8 页面卡片白底描边柔影 / 表头与数字同列视觉居中 / 小字 ≥11px
   红线：只显示数字与单位（双/天/%/件）；空区留白；不造数；不做跨店合并
   本次改版（2026-11-04 小丁 7 条）：
     ① 删「271天以上占比」列（oldCell 已删；合格指标表里的同名行保留不动）
     ② 表头 SPU 列锁死（th 补 pin1）
     ③ 四个表头加原生 hover 注释（title），口径文字只出现在表头
     ④ 「较上周/较两周前增减」两列 → 「较7天/较30天/较90天增减」三列（r.ageChange7d/30d/90d）
     ⑤ 表头可点排序：升序 → 降序 → 回原序，右侧 ▲/▼ 指示；只影响明细表
     ⑥ 明细表上方加可售库存筛选条（全部 / >10 / <10），与判定分布筛选叠加生效
     ⑦ 「运营」列插在 SPU 之后（款号 → 运营，与站点款号矩阵同源）
   顺带：章节编号「三、SPU 明细」改为「二、SPU 明细」
   2026-11-04 再改版（小丁）：13 周五段柱状图色块 hover 放大 + 气泡
     · 每段 rect 加 class="ar-wk-seg" + data-i（周序号）/ data-b（段序号）
     · 放大：CSS scale(1.07)，transform-box:fill-box + transform-origin:50% 100%（底边居中）
     · 绘制顺序改为「由上往下画」：下层段后画 → 放大的段压在上层段之上，不会被遮
     · 气泡 .ar-wk-tip（浅色玻璃，挂 body，fixed 跟随鼠标），事件委托在 svg 上
   2026-11-04 再改版（小丁）：「运营」列改为与站点款号矩阵同源
     · 映射表 = spu_owner.json(direct) + spu_owner_manual.json(人工补录覆盖)，由 build_age_report.py 内嵌
     · 站点页面直接读 window.__SPUOWNER（与款号矩阵逐字同一份），独立 HTML 页读内嵌 ownerMap
     · 查找规则照抄站内 spuOwner()：键=款号去非字母数字并转大写 → 精确命中
       → 「键长≥4 且互为子串」模糊命中 → 都没有算 JASON
     · 数据层不再自算「发货记录运营众数」（那是另一套人名，与站点对不上）
   2026-11-04 v1.8（小丁 4 条）：
     · 明细表精简掉 1 列：只剩 SPU + 运营 + 数值列
     · 30 天动销改纯出库（不减退货：退货会自动进下周可售库存，再减等于重复扣）
     · 周转天数 = 平均 FBA 可售 ÷ 近30天日均出库；周转次数 = 近30天出库 ÷ 平均 FBA 可售
     · 库存可售天数 = 当前 FBA 可售 ÷ 近30天日均出库
     · 13 周五段柱 hover：该段双数/占比 + 较 7/30/90 天增减（对标） */
(function(){
  var KEY = ["0-90天","91-180天","181-270天","271-365天","365天以上"];
  var BCOL = ["#cfd8e0","#7cb6e6","#f0b429","#ef8080","#c8102e"];
  /* 判定档位＝库龄占比目标（2026-11-05 小丁给的目标表）：
     90天以内 ≥80% ｜ 91-180天 ≤15% ｜ 181-365天 ≤5% ｜ 365天以上 0%
     一个款只落一档：按最老的一档超标归类 */
  var JUDGE_ORDER = ["合格","91-180天占比超线","181-365天占比超线","365天以上有货"];
  var JUDGE_COLOR = {"合格":"#2f855a","91-180天占比超线":"#b45309","181-365天占比超线":"#2b6ea3","365天以上有货":"#c8102e"};
  var TAG_CLS = {"合格":"ar-t-ok","91-180天占比超线":"ar-t-many","181-365天占比超线":"ar-t-low","365天以上有货":"ar-t-bad","尾货":"ar-t-tail"};

  /* 明细表展示门槛：在仓库龄库存 ≥ 10 双才列。
     例外：有在途的款即使在仓只剩几双也要列（货在路上，必须看得见）。
     阈值 10 与站点 FBA 库龄矩阵表「严格 ≥10 双」同一把尺子。 */
  var MIN_STOCK = 10;

  /* 排序列类型：数值列按数值排，文本列按字符串排 */
  var SORT_TEXT = {spu:1, op:1, judge:1, risk:1, adv:1};
  /* 可售库存筛选档位 */
  var AVAIL_LABEL = {all:"全部", gt10:"可售库存>10", lt10:"可售库存<10"};

  /* ---------- 运营归属：与站点款号矩阵同一份映射 + 同一套查找规则 ----------
     唯一事实源：spu_owner.json(direct) + spu_owner_manual.json(人工补录覆盖 direct)，
     站内由 patch_spu_owner.py 注入 window.__SPUOWNER；独立 HTML 页用 build_age_report.py 内嵌的 ownerMap。
     规则照抄站内 spuOwner()：键 = 款号去掉非字母数字并转大写；先精确命中，
     再「键长 ≥4 且互为子串」模糊命中；都没有算 JASON（SPU_OWNER_DEFAULT）。 */
  var OWNER_MAP = {};
  function ownerOf(spu){
    var t = String(spu == null ? "" : spu).trim();
    if(!t) return "";
    var M = OWNER_MAP || {};
    var k = t.toUpperCase().replace(/[^A-Z0-9]/g, "");
    if(M[k]) return M[k];
    var keys = Object.keys(M);
    for(var i=0;i<keys.length;i++){
      if(keys[i].length >= 4 && (keys[i].indexOf(k) >= 0 || k.indexOf(keys[i]) >= 0)) return M[keys[i]];
    }
    return "JASON";
  }


  function esc(s){
    s = String(s == null ? "" : s);
    return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
            .replace(/"/g,"&quot;").replace(/'/g,"&#39;");
  }
  function fn(v, dec){
    if(v === null || v === undefined || v === "") return "—";
    var n = Number(v);
    if(!isFinite(n)) return "—";
    if(dec) return n.toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return Math.round(n).toLocaleString("en-US");
  }
  function fd(v){
    if(v === null || v === undefined) return "—";
    var n = Number(v);
    if(!isFinite(n)) return "—";
    if(n >= 999) return "999+";
    return String(Math.round(n));
  }
  function fp(v){
    if(v === null || v === undefined) return "—";
    var n = Number(v);
    if(!isFinite(n)) return "—";
    return n.toFixed(1);
  }

  /* ---------- 判定分布条（纯 SVG，可点击联动下方 SPU 表） ----------
     每段 / 每个图例都带 data-j 判定类别；点击后下方「二、SPU 明细」按该类别
     筛选显示，并滚动到该区块。 */
  function svgJudge(cnt){
    var W = 980, H = 96, total = 0, i, x = 0, p = [];
    for(i=0;i<JUDGE_ORDER.length;i++) total += Number(cnt[JUDGE_ORDER[i]]) || 0;
    if(!total) total = 1;
    for(i=0;i<JUDGE_ORDER.length;i++){
      var k = JUDGE_ORDER[i], v = Number(cnt[k]) || 0, w = v / total * W;
      if(w > 0){
        p.push('<g class="ar-jseg" data-j="'+esc(k)+'" role="button" tabindex="0">');
        p.push('<rect x="'+x.toFixed(1)+'" y="18" width="'+w.toFixed(1)+'" height="34" fill="'+JUDGE_COLOR[k]+'"/>');
        p.push('<text x="'+(x + w/2).toFixed(1)+'" y="40" font-size="11" fill="#fff" text-anchor="middle">'+v+'</text>');
        p.push('</g>');
      }
      x += w;
    }
    var lx = 14;
    for(i=0;i<JUDGE_ORDER.length;i++){
      var k2 = JUDGE_ORDER[i], v2 = Number(cnt[k2]) || 0;
      var lab = k2+' '+v2+' 个', tw = 0, ci, cl;
      for(ci=0;ci<lab.length;ci++){
        cl = lab.charAt(ci);
        tw += (/[\u4e00-\u9fa5\uff00-\uffef]/.test(cl)) ? 12 : 6.5;
      }
      if(v2 > 0){
        p.push('<g class="ar-jseg" data-j="'+esc(k2)+'" role="button" tabindex="0">');
        p.push('<rect x="'+lx.toFixed(1)+'" y="66" width="10" height="10" fill="'+JUDGE_COLOR[k2]+'"/>');
        p.push('<text x="'+(lx+16).toFixed(1)+'" y="75" font-size="11" fill="#41505f">'+esc(lab)+'</text>');
        p.push('</g>');
      }else{
        p.push('<rect x="'+lx.toFixed(1)+'" y="66" width="10" height="10" fill="'+JUDGE_COLOR[k2]+'"/>');
        p.push('<text x="'+(lx+16).toFixed(1)+'" y="75" font-size="11" fill="#8a97a5">'+esc(lab)+'</text>');
      }
      lx += 16 + tw + 22;
    }
    return '<svg viewBox="0 0 '+W+' '+H+'" width="100%" height="'+H+'" role="img">'+p.join("")+'</svg>';
  }

  /* ---------- 店级 13 周五段堆叠柱（纯 SVG，色块 hover 放大 + 气泡） ----------
     每个堆叠段带 class="ar-wk-seg" + data-i（周序号）/ data-b（段序号），
     交互用事件委托（不逐个绑监听）。
     绘制顺序：由上往下画（下层段后画）→ hover 放大的段压在上层段之上，不会被遮。 */
  /* ---------- 店级 13 周五段堆叠柱（纯 SVG，色块 hover 放大 + 气泡） ----------
     每个堆叠段带 class="ar-wk-seg" + data-i（周序号）/ data-b（段序号），
     交互用事件委托（不逐个绑监听）。
     绘制顺序：由上往下画（下层段后画）→ hover 放大的段压在上层段之上，不会被遮。

     ★ 2026-11-05 小丁：「365天以上的色块太小了，我点不到」
       1) 非零段给最小可见高度 MINSEG，同柱内从最大段回收 → 柱总高与坐标轴刻度完全不变；
       2) 命中判定改成按几何算（weekHit）：指针落在柱底基线附近也算命中那最细的一段；
       3) 命中的段画焦点框（ar-wk-fx，精确贴合该段 + 深色描边）→ 一眼看清指的是哪一段。 */
  var MINSEG = 4;      /* 非零段最小可见高度（SVG 用户单位） */
  var BASEGRAB = 10;   /* 柱底段在基线下方额外的可点范围 */

  /* 几何：绘制与命中判定共用同一份，保证「指到哪就是哪」 */
  function weekGeom(series){
    var W = 980, H = 260, ml = 46, mr = 14, mt = 14, mb = 34;
    var iw = W - ml - mr, ih = H - mt - mb, n = (series||[]).length, i, k;
    var mx = 0;
    for(i=0;i<n;i++){
      var bb = (series[i]||{}).bands || [], t = 0;
      for(k=0;k<5;k++) t += Number(bb[k]) || 0;
      if(t > mx) mx = t;
    }
    if(!mx) mx = 1;
    var bw = iw / Math.max(n,1), cols = [];
    for(i=0;i<n;i++){
      var b2 = (series[i]||{}).bands || [];
      var v = [], raw = [], sumRaw = 0, need = 0, hi = -1, hiV = -1;
      for(k=0;k<5;k++){
        var vv = Number(b2[k]) || 0;
        v.push(vv);
        var hh = vv / mx * ih;
        raw.push(hh); sumRaw += hh;
        if(hh > hiV){ hiV = hh; hi = k; }
      }
      var base = [];
      for(k=0;k<5;k++) base[k] = raw[k];
      for(k=0;k<5;k++) if(v[k] > 0 && raw[k] < MINSEG) need += MINSEG - raw[k];
      if(need > 0){
        if(hi >= 0 && raw[hi] >= need && !(v[hi] > 0 && raw[hi] < MINSEG)){
          base[hi] = raw[hi] - need;                              /* 从最大段回收 → 柱总高不变 */
          for(k=0;k<5;k++) if(v[k] > 0 && raw[k] < MINSEG) base[k] = MINSEG;
        }else{
          var sumAdj = 0;
          for(k=0;k<5;k++) sumAdj += (v[k] > 0 && raw[k] < MINSEG) ? MINSEG : raw[k];
          var f = sumRaw > 0 ? sumRaw / sumAdj : 1;                /* 整列都太小 → 按比例摊 */
          for(k=0;k<5;k++) base[k] = ((v[k] > 0 && raw[k] < MINSEG) ? MINSEG : raw[k]) * f;
        }
      }
      var x0 = ml + i*bw + bw*0.18, w = bw*0.64;
      var bands = [], y = mt + ih;
      for(k=4;k>=0;k--){                                          /* k=4（365天以上）在柱底 */
        y -= base[k];
        bands[k] = {k:k, v:v[k], y:y, h:base[k]};
      }
      cols.push({i:i, x0:x0, w:w, bands:bands});
    }
    return {W:W, H:H, ml:ml, mr:mr, mt:mt, mb:mb, iw:iw, ih:ih, bw:bw, mx:mx, n:n, cols:cols};
  }

  function svgWeek(series){
    if(!series || !series.length) return "";
    var G = weekGeom(series), p = [], i, k, c, b;
    for(i=0;i<G.cols.length;i++){
      c = G.cols[i];
      for(k=0;k<5;k++){
        b = c.bands[k];
        if(!b || b.v <= 0) continue;                              /* 0 值不画色块 → 留白 */
        p.push('<rect class="ar-wk-seg" data-i="'+i+'" data-b="'+k+'" x="'+c.x0.toFixed(1)+'" y="'+b.y.toFixed(1)+'"'
             + ' width="'+c.w.toFixed(1)+'" height="'+b.h.toFixed(1)+'" fill="'+BCOL[k]+'"/>');
      }
      p.push('<text x="'+(c.x0+c.w/2).toFixed(1)+'" y="'+(G.mt+G.ih+14)+'" font-size="11" fill="#8a97a5" text-anchor="middle">'+esc((series[i].d||"").slice(5))+'</text>');
    }
    for(k=0;k<5;k++){
      var yy = G.mt + G.ih - G.ih*k/4;
      p.push('<line x1="'+G.ml+'" y1="'+yy.toFixed(1)+'" x2="'+(G.ml+G.iw)+'" y2="'+yy.toFixed(1)+'" stroke="#e8edf2"/>');
      p.push('<text x="'+(G.ml-6)+'" y="'+(yy+3).toFixed(1)+'" font-size="11" fill="#8a97a5" text-anchor="end">'+fn(G.mx*k/4)+'</text>');
    }
    /* 焦点框：命中哪段就罩在哪段上（最小 SEGHIT 高），极细段也能一眼看清 */
    p.push('<rect class="ar-wk-fx" x="0" y="0" width="0" height="0" style="display:none" pointer-events="none"/>');
    var leg = "";
    for(k=0;k<5;k++) leg += '<span class="ar-legend"><i style="background:'+BCOL[k]+'"></i>'+KEY[k]+'</span>';
    return '<svg class="ar-wk-svg" viewBox="0 0 '+G.W+' '+G.H+'" width="100%" height="'+G.H+'" role="img">'+p.join("")+'</svg>'
         + '<div class="ar-legend">'+leg+'</div>';
  }

  /* ---------- 柱色块 hover 气泡（§6 浅色玻璃，挂仓库层，fixed 跟随鼠标） ---------- */
  var wkTip = null;
  /* ★ 气泡必须挂在仓库层里，不能挂 body：
     站内 CSS 有 body.lv1-wh > *:not(#lv1Menu):not(#lv1WhLayer){display:none !important}，
     挂 body 的气泡进仓库层就被整条规则隐藏 → 鼠标指过去永远不冒泡（2026-11-05 修）。 */
  function wkTipHost(){
    return document.getElementById("lv1WhLayer") || document.body || document.documentElement;
  }
  function wkTipEl(){
    if(!wkTip || !wkTip.parentNode){
      wkTip = document.createElement("div");
      wkTip.className = "ar-wk-tip";
      wkTip.style.display = "none";
      wkTipHost().appendChild(wkTip);
    }
    return wkTip;
  }
  function hideWeekTip(){ if(wkTip) wkTip.style.display = "none"; }
  /* 气泡贴着色块放：位置取色块自身的 bounding rect，不靠鼠标坐标，
     鼠标坐标异常（触屏 / 某些内置浏览器）时也不会跑出可视区 */
  function placeTip(el, seg, t, x, y){
    var tw = t.offsetWidth || 220, th = t.offsetHeight || 150;
    var left, top, r = null;
    try{ r = seg.getBoundingClientRect(); }catch(e){ r = null; }
    if(r && (r.width || r.height)){
      left = r.right + 12;
      if(left + tw > window.innerWidth - 8) left = r.left - tw - 12;
      if(left < 8) left = (x || 0) + 16;
      top = r.top + r.height / 2 - th / 2;
    } else {
      left = (x || 0) + 16;
      top = (y || 0) - th - 14;
    }
    t.style.left = Math.max(8, Math.min(window.innerWidth - tw - 8, left)) + "px";
    t.style.top = Math.max(8, Math.min(window.innerHeight - th - 8, top)) + "px";
  }
  /* 日期工具：只认 YYYY-MM-DD，解析不了就当没有 */
  function wkDate(s){
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ""));
    if(!m) return null;
    var d = new Date(Number(m[1]), Number(m[2])-1, Number(m[3]));
    return isFinite(d.getTime()) ? d : null;
  }
  /* 参照周：以被指的那一周为锚，往前找日期最接近（该周 − N 天）的周点。
     实际差值在 ±10 天以内、且确实更早，才算数；否则没有参照周。 */
  function wkRef(series, i, days){
    var anchor = wkDate((series[i]||{}).d);
    if(!anchor) return null;
    var target = anchor.getTime() - days*86400000;
    var best = null, bestAbs = Infinity, k;
    for(k=0;k<series.length;k++){
      var dt = wkDate((series[k]||{}).d);
      if(!dt) continue;
      var diff = Math.round((anchor.getTime() - dt.getTime())/86400000);  /* 参照周比锚点早多少天 */
      if(diff <= 0) continue;                                            /* 必须更早 */
      var ad = Math.abs(diff - days);
      if(ad < bestAbs){ bestAbs = ad; best = {i:k, d:series[k].d, diff:diff}; }
    }
    if(!best || bestAbs > 10) return null;
    return best;
  }
  function wkSum(bands){
    var t = 0, k;
    for(k=0;k<5;k++) t += Number(bands[k]) || 0;
    return t;
  }
  function showWeekTip(el, seg, x, y){
    var series = el.__arSeries || [];
    var i = Number(seg.getAttribute("data-i")), b = Number(seg.getAttribute("data-b"));
    var cur = series[i];
    if(!cur || !cur.bands) { hideWeekTip(); return; }
    var bands = cur.bands || [];
    var sum = wkSum(bands);
    var val = Number(bands[b]) || 0;
    var pct = sum > 0 ? val / sum * 100 : 0;
    var h = '<div class="at-hd"><b>'+esc(KEY[b]||("第"+(b+1)+"段"))+'</b><span>'+esc((cur.d||"").slice(5))+'</span></div>';
    h += '<div class="at-r"><span>该段</span><b>'+fn(val)+' 双 · 占 '+pct.toFixed(1)+'%</b></div>';
    var specs = [[7,"较 7 天前"],[30,"较 30 天前"],[90,"较 90 天前"]], s, q;
    for(s=0;s<specs.length;s++){
      var days = specs[s][0], label = specs[s][1];
      var ref = wkRef(series, i, days);
      if(!ref){
        h += '<div class="at-r"><span>'+esc(label)+'</span><b>—</b></div>';
        continue;
      }
      var rb = (series[ref.i].bands || []);
      var rsum = wkSum(rb);
      var rval = Number(rb[b]) || 0;
      var rpct = rsum > 0 ? rval / rsum * 100 : 0;
      var dv = val - rval;
      var dp = pct - rpct;
      var tag = (ref.diff === days) ? ("（"+(ref.d||"").slice(5)+"）") : ("（"+ref.diff+" 天，"+(ref.d||"").slice(5)+"）");
      h += '<div class="at-r"><span>'+esc(label+tag)+'</span><b>'
         + (dv > 0 ? "+" : "") + fn(dv) + ' 双 · ' + (dp > 0 ? "+" : "") + dp.toFixed(1) + ' 个百分点</b></div>';
    }
    var t = wkTipEl();
    /* 内容没变就不重排（mousemove 高频），只重新定位 */
    if(t.__arKey !== h){
      t.__arKey = h;
      t.innerHTML = h;
    }
    t.style.display = "block";
    placeTip(el, seg, t, x, y);
  }
  /* 命中判定：按几何算指针落在哪一段（不依赖 e.target，0.4px 的细段也能指到）
     规则：① 落在某段矩形内 → 就是那段；
           ② 没落在任何段里 → 取竖直方向最近的段（柱底那段在基线下方 BASEGRAB px 内也算命中）；
           ③ 离柱子太远（> BASEGRAB）→ 不算命中。 */
  function weekHit(svg, G, cx, cy){
    if(!svg || !G || !G.n || !G.cols.length) return null;
    var r = svg.getBoundingClientRect();
    if(!r.width || !r.height) return null;
    var sx = (cx - r.left) * (G.W / r.width);
    var sy = (cy - r.top) * (G.H / r.height);
    if(sx < G.ml || sx > G.ml + G.iw) return null;
    var idx = Math.floor((sx - G.ml) / G.bw);
    if(idx < 0 || idx >= G.cols.length) idx = 0;
    var col = G.cols[idx], k, b, best = null, bd = Infinity;
    for(k=0;k<5;k++){
      b = col.bands[k];
      if(!b || b.v <= 0) continue;
      if(sx < col.x0 || sx > col.x0 + col.w) continue;
      if(sy >= b.y && sy <= b.y + b.h) return {col:col, band:b};
    }
    for(k=0;k<5;k++){
      b = col.bands[k];
      if(!b || b.v <= 0) continue;
      var d = 0;
      if(sy < b.y) d = b.y - sy;
      else if(sy > b.y + b.h) d = sy - (b.y + b.h);
      if(d < bd){ bd = d; best = b; }
    }
    if(!best || bd > BASEGRAB) return null;
    return {col:col, band:best};
  }

  /* 事件委托：svg 上监听 mouseover / mousemove / click / mouseleave */
  function bindWeekTip(el){
    var svg = el.querySelector("svg.ar-wk-svg");
    if(!svg) return;
    var G = weekGeom(el.__arSeries || []);
    var fx = svg.querySelector("rect.ar-wk-fx");
    var onRect = null;
    function clearOn(){
      if(onRect && onRect.classList) onRect.classList.remove("on");
      onRect = null;
      if(fx) fx.style.display = "none";
    }
    function segRect(hit){
      if(!hit) return null;
      return svg.querySelector('.ar-wk-seg[data-i="'+hit.col.i+'"][data-b="'+hit.band.k+'"]');
    }
    function apply(hit){
      var r = segRect(hit);
      if(r !== onRect){
        clearOn();
        if(r && r.classList){ r.classList.add("on"); onRect = r; }
      }
      if(fx && r){
        /* 焦点框精确贴合该段（不放大、不盖住相邻段），只加深色描边说明「指的就是它」 */
        fx.setAttribute("x", r.getAttribute("x"));
        fx.setAttribute("y", hit.band.y.toFixed(1));
        fx.setAttribute("width", r.getAttribute("width"));
        fx.setAttribute("height", hit.band.h.toFixed(1));
        fx.setAttribute("fill", BCOL[hit.band.k]);
        fx.style.display = "block";
      }
    }
    function at(e){
      var hit = weekHit(svg, G, e.clientX, e.clientY);
      apply(hit);
      if(hit){
        var r = segRect(hit);
        if(r) showWeekTip(el, r, e.clientX, e.clientY);
        if(wkTip) wkTip.__arSticky = false;
      }else{
        clearOn();
        if(!(wkTip && wkTip.__arSticky)) hideWeekTip();
      }
      return hit;
    }
    svg.addEventListener("mouseover", function(e){ at(e); });
    /* 鼠标移动也刷新（不只靠 mouseover）：有些客户端 mouseover 不触发，
       只要鼠标在色块上移动，气泡就出得来 */
    svg.addEventListener("mousemove", function(e){ at(e); });
    /* 点一下也出气泡（触屏没有 hover 的兜底） */
    svg.addEventListener("click", function(e){
      var hit = at(e);
      if(!hit) return;
      wkTipEl().__arSticky = true;
    });
    svg.addEventListener("mouseleave", function(){
      clearOn();
      if(wkTip && wkTip.__arSticky) return;
      hideWeekTip();
    });
  }

  /* ---------- 库龄变化显示（双数 + 百分比） ---------- */
  function chg(c){
    if(!c) return "无数据";
    var s = (c.total > 0 ? "+" : "") + fn(c.total) + " 双";
    if(c.pct !== null && c.pct !== undefined) s += " (" + (c.pct > 0 ? "+" : "") + fp(c.pct) + "%)";
    return s;
  }
  /* 较X天增减列：无值显示 —（有值沿用 chg 格式，如 "+120 双 (+3.1%)"） */
  function chgCell(c){
    if(!c) return "—";
    return chg(c);
  }

  /* ---------- 判定标签：尾货档 / 四类判定 / 不参与判定 ---------- */
  function judgeCell(r){
    if(r.tail) return '<span class="ar-tag ar-t-tail">尾货</span>';
    if(r.judge) return '<span class="ar-tag '+(TAG_CLS[r.judge]||"")+'">'+esc(r.judge)+'</span>';
    return "—";
  }

  /* ---------- 是否列入明细表：在仓库龄库存 ≥ 10 双，或有在途 ---------- */
  function rowVisible(r){
    if((Number(r.stock)||0) >= MIN_STOCK) return true;
    if((Number(r.transitQty)||0) > 0) return true;
    return false;
  }

  /* ---------- 排序用：每行的排序键（数字列存数值，文本列存字符串，无值=null） ---------- */
  function numOrNull(v){
    if(v === null || v === undefined || v === "") return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }
  function chgTotal(c){
    if(!c) return null;
    return numOrNull(c.total);
  }
  function rowSortKey(r){
    var b = r.bands || [];
    return JSON.stringify({
      spu: String(r.spu == null ? "" : r.spu),
      op: ownerOf(r.spu),
      avail: numOrNull(r.avail),
      stock: numOrNull(r.stock),
      b0: numOrNull(b[0]), b1: numOrNull(b[1]), b2: numOrNull(b[2]),
      b3: numOrNull(b[3]), b4: numOrNull(b[4]),
      m30: numOrNull(r.move30),
      td: numOrNull(r.turnDays),
      tt: numOrNull(r.turns),
      cd: numOrNull(r.coverDays),
      trq: numOrNull(r.transitQty),
      c7: chgTotal(r.ageChange7d), c30: chgTotal(r.ageChange30d), c90: chgTotal(r.ageChange90d),
      judge: r.tail ? "尾货" : String(r.judge == null ? "" : r.judge),
      risk: r.risk ? "有" : "",
      adv: String(r.advice == null ? "" : r.advice)
    });
  }
  function cmpText(a, b){
    a = String(a == null ? "" : a);
    b = String(b == null ? "" : b);
    if(a === b) return 0;
    try{ return a.localeCompare(b, "zh-Hans-CN", {numeric:true, sensitivity:"base"}); }
    catch(e){ return a < b ? -1 : 1; }
  }
  function cmpByKey(a, b, key, dir){
    if(SORT_TEXT[key]){
      var r = cmpText(a[key], b[key]);
      return dir > 0 ? r : -r;
    }
    var an = (a[key] === null || a[key] === undefined);
    var bn = (b[key] === null || b[key] === undefined);
    if(an && bn) return 0;
    if(an) return 1;          /* 无值永远排最后（升降序都一样） */
    if(bn) return -1;
    if(a[key] === b[key]) return 0;
    return (dir > 0 ? 1 : -1) * (a[key] < b[key] ? -1 : 1);
  }

  /* ---------- 二、SPU 明细（库存判定分布 + 筛选条 + 明细表） ----------
     独立报告页 / 报告弹层 / 站点 FBA 卡内嵌 三处共用这一段，内容完全同源。
     inline=true：不输出「二、SPU 明细」大标题（页面自己有大标题），只出内容。 */
  function secDetail(D, inline){
    var k = D.kpi || {}, rows = D.rows || [], i, r;
    var vis = [], hid = 0;
    for(i=0;i<rows.length;i++){ if(rowVisible(rows[i])) vis.push(rows[i]); else hid++; }
    var h = [];
    h.push('<div class="ar-card"' + (inline ? ' data-ar-sec="1"' : '') + '>');
    h.push('<h3>库存判定分布</h3>');
    h.push(svgJudge(k.judgeCounts || {}));
    h.push('</div>');
    /* 可售库存筛选条（与判定分布筛选叠加，互不覆盖） */
    h.push('<div class="ar-fbar2" data-ar-fbar2="1"><span class="ar-flabel">可售库存</span>'
         + '<button type="button" class="ar-fchip on" data-f="all">全部</button>'
         + '<button type="button" class="ar-fchip" data-f="gt10">可售库存&gt;10</button>'
         + '<button type="button" class="ar-fchip" data-f="lt10">可售库存&lt;10</button>'
         + '<span class="ar-fstate">当前：<b>全部</b> · '+vis.length+' 个款号</span></div>');
    /* 判定分布点击后的当前筛选状态条 */
    h.push('<div class="ar-fbar" data-ar-fbar="1"></div>');
    h.push('<div class="ar-tblwrap" data-ar-tbl="1"><table><thead><tr>');
    h.push('<th class="l pin1" data-k="spu">SPU<span class="ar-sort"></span></th>');
    h.push('<th data-k="op">运营<span class="ar-sort"></span></th>');
    h.push('<th data-k="avail">可售库存<span class="ar-sort"></span></th>');
    h.push('<th data-k="stock">在仓库龄库存<span class="ar-sort"></span></th>');
    for(i=0;i<KEY.length;i++) h.push('<th data-k="b'+i+'">'+KEY[i]+'<span class="ar-sort"></span></th>');
    h.push('<th data-k="m30" title="近30天出库双数（不减退货）">30天动销<span class="ar-sort"></span></th>');
    h.push('<th data-k="td" title="平均 FBA 可售库存 ÷ 近30天日均出库">周转天数<span class="ar-sort"></span></th>');
    h.push('<th data-k="tt" title="近30天出库 ÷ 平均 FBA 可售库存（当前可售与30天前可售均值）">周转次数<span class="ar-sort"></span></th>');
    h.push('<th data-k="cd" title="当前 FBA 可售库存 ÷ 近30天日均出库">库存可售天数<span class="ar-sort"></span></th>');
    h.push('<th data-k="trq">在途<span class="ar-sort"></span></th>');
    h.push('<th data-k="c7">较7天增减（双）<span class="ar-sort"></span></th>');
    h.push('<th data-k="c30">较30天增减（双）<span class="ar-sort"></span></th>');
    h.push('<th data-k="c90">较90天增减（双）<span class="ar-sort"></span></th>');
    h.push('<th data-k="judge">判定<span class="ar-sort"></span></th>');
    h.push('<th data-k="risk">断货风险<span class="ar-sort"></span></th>');
    h.push('<th class="l" data-k="adv">建议<span class="ar-sort"></span></th>');
    h.push('</tr></thead><tbody>');
    for(i=0;i<vis.length;i++){
      r = vis[i];
      var bands = r.bands || [];
      h.push('<tr data-i="'+i+'" data-j="'+esc(r.judge||"")+'" data-t="d" data-avail="'+esc(String(Number(r.avail)||0))+'" data-k="'+esc(rowSortKey(r))+'"'+(r.risk ? ' class="risk"' : '')+'>');
      h.push('<td class="l pin1" data-c="spu" title="'+esc(r.spu)+'"><b>'+esc(r.spu)+'</b></td>');
      var ow = ownerOf(r.spu);
      h.push('<td data-c="op">'+(ow ? esc(ow) : "—")+'</td>');
      h.push('<td data-c="avail">'+fn(r.avail)+'</td>');
      h.push('<td data-c="stock"><b>'+fn(r.stock)+'</b></td>');
      for(var j=0;j<5;j++) h.push('<td data-c="b'+j+'">'+fn(bands[j])+'</td>');
      h.push('<td data-c="m30">'+fn(r.move30)+'</td>');
      h.push('<td data-c="td">'+fd(r.turnDays)+'</td>');
      h.push('<td data-c="tt">'+(r.turns === null || r.turns === undefined ? "—" : fp(r.turns))+'</td>');
      h.push('<td data-c="cd">'+fd(r.coverDays)+'</td>');
      h.push('<td data-c="trq">'+(r.transitQty ? fn(r.transitQty) : "—")+'</td>');
      h.push('<td class="chg" data-c="c7">'+esc(chgCell(r.ageChange7d))+'</td>');
      h.push('<td class="chg" data-c="c30">'+esc(chgCell(r.ageChange30d))+'</td>');
      h.push('<td class="chg" data-c="c90">'+esc(chgCell(r.ageChange90d))+'</td>');
      h.push('<td data-c="judge">'+judgeCell(r)+'</td>');
      h.push('<td data-c="risk">'+(r.risk ? '<span class="ar-tag ar-t-risk">有</span>' : "—")+'</td>');
      h.push('<td class="adv" data-c="adv">'+esc(r.advice)+'</td>');
      h.push('</tr>');
    }
    h.push('</tbody></table></div>');
    h.push('<div class="ar-tip" data-ar-tip="1" data-total="'+rows.length+'">显示 '+vis.length+' / '+rows.length+' 个款号 · 已隐藏 '+hid+' 个 10 双以下且无在途</div>');
    return h.join("");
  }

  /* ---------- KPI 条（前台与报告页共用） ---------- */
  /* compact=true（站点 FBA 库存卡内）：FBA 可售 / 在仓库龄库存 由上方「库存构成」区出，这里不重复。
     独立报告页 compact=false：全部指标都出。 */
  /* 2026-11-05 小丁：周转次数 / 断货风险 SPU / 有库龄款号 / 不合格款号在仓库龄库存
     四个指标与明细表、周转天数重复（截图圈出要求删），全部去掉。 */
  function kpiHTML(D, compact){
    var k = (D || {}).kpi || {}, h = [];
    function kpi(v, unit, label, warn){
      h.push('<div class="ar-kpi'+(warn ? " warn" : "")+'"><b>'+v+(unit ? '<i>'+unit+'</i>' : "")+'</b><span>'+esc(label)+'</span></div>');
    }
    if(!compact){
      kpi(fn(k.avail),"双","FBA 可售");
      kpi(fn(k.ageStock),"双","在仓库龄库存");
    }
    kpi(fn(k.move30),"双","近30天动销");
    kpi(fp(k.daily30),"双/天","30天日均");
    kpi(fp(k.daily90),"双/天","90天日均");
    kpi(fd(k.turnDays),"天","周转天数");
    return h.join("");
  }

  /* ---------- 合格指标表（前台与报告页共用） ---------- */
  /* ---------- 库龄占比目标（前台与报告页共用） ----------
     只出 4 个库龄占比目标：当前值 + 目标线 + 达标款号数。
     周转天数 / 周转次数 已在 KPI 条里，不再重复出。 */
  function critHTML(D){
    var k = (D || {}).kpi || {};
    var tp = k.targetPass || {}, rt = k.ratios || {};
    var jd = k.judgedCount || 0, h = [];
    var R = [["r0","90天以内库龄占比","≥ 80%",80,"ge"],
             ["r1","91-180天库龄占比","≤ 15%",15,"le"],
             ["r2","181-365天库龄占比","≤ 5%",5,"le"],
             ["r3","365天以上库龄占比","= 0%",0,"le"]];
    for(var i=0;i<R.length;i++){
      var kk = R[i][0], cur = rt[kk];
      var has = (cur !== undefined && cur !== null);
      var n = Number(cur);
      var ok = !has ? null : (R[i][4] === "ge" ? (n >= R[i][3]) : (n <= R[i][3]));
      h.push('<div class="ar-kpi crit' + (ok === null ? "" : (ok ? " ok" : " bad")) + '">'
        + '<b>' + (has ? fp(cur) + "%" : "—") + '</b>'
        + '<span>' + R[i][1] + '</span>'
        + '<u>' + R[i][2] + ' · 达标 ' + (tp[kk] === undefined || tp[kk] === null ? "—" : tp[kk] + " / " + jd) + '</u></div>');
    }
    return h.join("");
  }

  /* 指标区 = KPI 条 + 库龄占比目标，合成同一片网格（2026-11-05 小丁：别单独再套一个框） */
  function kpiBlock(D, compact){
    return '<div class="ar-kpis">' + kpiHTML(D, compact) + critHTML(D) + '</div>';
  }

  /* ---------- 季节性备货提示（仓库 FBA 库存卡内，单店） ---------- */
  /* 数据：window.__SEASON（build_seasonal_spu.py 产出 data/seasonal_spu.json）
     只给事实数字：旺季窗口 / 销量，不臆造海运前置期，不展示缺口 */
  /* 旺季备货：横向滑动窗口，一款一张卡（图片 + 款号 + 旺季 + 销量）
     2026-11-05 小丁：不要一堆数据表，用滑动窗口展示 SPU 和图片。
     2026-11-05 小丁 17:1x：卡片只展示销量（年销 / 旺季月均），不展示缺口。
     2026-11-05 小丁 17:4x：销量范围重新规定 = 2025 年整年（24 年不看），
        页面上「年销」一律标成「2025年销」，免得跟领星后台对不上时不知道是哪个口径。 */
  /* 2026-11-09 小丁：前台不要展示我们的计算逻辑 ——
     「未入选说明行」（都没有销量 / 销量不足门槛 / 已有采购单在途）全部撤掉，
     页面上只留推荐卡片本身；被筛掉的款号与原因仍留在 data/seasonal_spu.json 里可追溯。 */

  function seasonHTML(S){
    S = S || {};
    var items = S.items || [], h = [], i;
    var seas = S.seasons || [{year:2025, label:"25春夏"}, {year:2026, label:"26春夏"}];
    if(!items.length){
      h.push('<div class="ar-card">');
      h.push('<div class="ar-empty">本店没有需要备货的旺季款</div>');
      h.push('</div>');
      return h.join("");
    }
    /* 标题栏只留「旺季备货建议」：窗口/款数/合计那行是计算口径，2026-11-09 小丁要求前台不展示 */
    h.push('<div class="ar-card">');
    h.push('<div class="ar-swin-hd"><b>旺季备货建议</b></div>');
    h.push('<div class="ar-swin" data-ar-swin="1">');
    for(i=0;i<items.length;i++){
      var it = items[i];
      h.push('<div class="ar-swin-c" title="' + esc(it.hint || "") + '">');
      h.push('<div class="ar-swin-img">'
        + (it.img ? '<img src="' + esc(it.img) + '" alt="' + esc(it.spu) + '" loading="lazy">'
                  : '<span class="ar-swin-noimg">' + esc(it.spu) + '</span>')
        + '</div>');
      h.push('<div class="ar-swin-b">' + esc(it.spu) + '</div>');
      h.push('<div class="ar-swin-s">' + esc(it.seasonLabel || "") + (it.owner ? ' · ' + esc(it.owner) : '') + '</div>');
      /* 25春夏 / 26春夏 在卡片内并排两列（2026-11-05 小丁：字的排版展示两列，卡片本身仍一行一个） */
      /* 2026-11-09 小丁：月均每年单独算 → 两列各带自己的月均；不再显示两年合并的「旺季月均」 */
      h.push('<div class="ar-swin-2col">'
        + '<div class="ar-swin-g"><span>' + esc(seas[0].label) + '</span><b>' + fn(it.s25) + '</b><i>双</i>'
        + '<u class="ar-swin-m">月均 ' + fn(it.m25) + ' 双/月</u></div>'
        + '<div class="ar-swin-y"><span>' + esc(seas[1].label) + '</span><b>' + fn(it.s26) + '</b><i>双</i>'
        + '<u class="ar-swin-m">月均 ' + fn(it.m26) + ' 双/月</u></div>'
        + '</div>');
      h.push('</div>');
    }
    h.push('</div></div>');
    return h.join("");
  }

  /* ---------- 主体渲染 ---------- */
  /* 13 周五段库龄结构（独立报告页带小标题；站点前台由 fm-sec 标题承担，不重复） */
  function weekHTML(D, withTitle){
    var h = [];
    h.push('<div class="ar-card">');
    if(withTitle) h.push('<h3>店级 13 周五段库龄结构（双）</h3>');
    h.push(svgWeek((D.shopTrend || {}).series));
    h.push('</div>');
    return h.join("");
  }
  /* SPU 明细（前台与报告页共用同一份渲染）；库龄占比目标已移进指标区，这里不再重复出 */
  function detailHTML(D, headTag, headText, inline){
    var h = [];
    h.push(secDetail(D, !!inline));
    return h.join("");
  }
  function renderBody(D, opt){
    opt = opt || {};
    /* 站点页面用 window.__SPUOWNER（与款号矩阵同一份），独立页用内嵌 ownerMap */
    OWNER_MAP = (window.__SPUOWNER && Object.keys(window.__SPUOWNER).length) ? window.__SPUOWNER : (D.ownerMap || {});
    var h = [];
    h.push(kpiBlock(D, false));
    h.push('<h2>一、库龄结构</h2>');
    h.push(weekHTML(D, true));
    h.push('<h2 data-ar-sec="1">二、SPU 明细</h2>');
    h.push(detailHTML(D, "h3", "", true));
    return h.join("");
  }

  /* ---------- 判定分布点击联动 ----------
     点判定类别 → 明细表按该类别筛选显示 + 滚动到「二、SPU 明细」
     再点同一类别或点「显示全部」→ 恢复该维度全量（另一维度筛选不受影响） */
  function markSegs(el, judge){
    var segs = el.querySelectorAll(".ar-jseg");
    for(var i=0;i<segs.length;i++){
      var on = (judge !== null && segs[i].getAttribute("data-j") === judge);
      if(on) segs[i].classList.add("on"); else segs[i].classList.remove("on");
    }
  }
  /* 可售库存筛选是否命中该行 */
  function availMatch(tr, mode){
    if(!mode || mode === "all") return true;
    var a = Number(tr.getAttribute("data-avail"));
    if(!isFinite(a)) return false;
    return mode === "gt10" ? (a > 10) : (a < 10);
  }
  /* 两个筛选叠加生效：判定分布筛选 × 可售库存筛选，只影响明细表 */
  function applyFilters(el){
    var judge = (el.__arJudge === undefined || el.__arJudge === null) ? null : el.__arJudge;
    var mode = el.__arAvail || "all";
    var trs = el.querySelectorAll("[data-ar-tbl] tbody tr");
    var n = 0, i;
    for(i=0;i<trs.length;i++){
      var t = trs[i];
      var okJ = (judge === null) || (t.getAttribute("data-j") === judge);
      var show = okJ && availMatch(t, mode);
      t.style.display = show ? "" : "none";
      if(show) n++;
    }
    /* 判定筛选状态条：显隐只用 class .on（不要用 style.display） */
    var bar = el.querySelector("[data-ar-fbar]");
    if(bar){
      if(judge === null){
        bar.classList.remove("on");
        bar.innerHTML = "";
      }else{
        bar.classList.add("on");
        bar.innerHTML = '当前筛选：<b>'+esc(judge)+'</b> · '+n+' 个款号'
          + '<button type="button" class="ar-fclear">显示全部</button>';
        var btn = bar.querySelector(".ar-fclear");
        btn.addEventListener("click", function(ev){
          ev.stopPropagation();
          setJudge(el, null);
        });
      }
    }
    /* 可售库存筛选条：当前档位 + 当前可见款数 */
    var bar2 = el.querySelector("[data-ar-fbar2]");
    if(bar2){
      var chips = bar2.querySelectorAll(".ar-fchip");
      for(i=0;i<chips.length;i++){
        var m = chips[i].getAttribute("data-f");
        if(m === mode) chips[i].classList.add("on"); else chips[i].classList.remove("on");
      }
      var stt = bar2.querySelector(".ar-fstate");
      if(stt) stt.innerHTML = '当前：<b>'+esc(AVAIL_LABEL[mode]||mode)+'</b> · '+n+' 个款号';
    }
    /* 底部计数跟着筛选走 */
    var tip = el.querySelector("[data-ar-tip]");
    if(tip){
      var total = Number(tip.getAttribute("data-total")) || trs.length;
      var txt = '显示 '+n+' / '+total+' 个款号 · 已隐藏 '+(total - n)+' 个';
      if(judge === null && mode === "all") txt += ' 10 双以下且无在途';
      tip.textContent = txt;
    }
    markSegs(el, judge);
  }
  function setJudge(el, judge){
    el.__arJudge = judge;
    applyFilters(el);
    if(judge !== null){
      var sec = el.querySelector("[data-ar-sec]");
      if(sec && sec.scrollIntoView) sec.scrollIntoView({behavior:"smooth", block:"start"});
      var td = el.querySelector("[data-ar-tbl]");
      if(td) td.scrollTop = 0;
    }
  }
  function setAvail(el, mode){
    el.__arAvail = mode || "all";
    applyFilters(el);
  }
  function bindJudge(el){
    var segs = el.querySelectorAll(".ar-jseg");
    for(var i=0;i<segs.length;i++){
      segs[i].addEventListener("click", function(){
        var j = this.getAttribute("data-j");
        setJudge(el, (el.__arJudge === j) ? null : j);
      });
      segs[i].addEventListener("keydown", function(ev){
        if(ev.key === "Enter" || ev.key === " " || ev.keyCode === 13){
          ev.preventDefault();
          var j2 = this.getAttribute("data-j");
          setJudge(el, (el.__arJudge === j2) ? null : j2);
        }
      });
    }
  }
  function bindAvail(el){
    var chips = el.querySelectorAll(".ar-fbar2 .ar-fchip");
    for(var i=0;i<chips.length;i++){
      chips[i].addEventListener("click", function(ev){
        ev.stopPropagation();
        setAvail(el, this.getAttribute("data-f"));
      });
    }
  }

  /* ---------- 表头排序 ----------
     点表头：升序 → 降序 → 回原序；右侧 ▲/▼ 指示。
     只重排明细表 tbody，不动判定分布图与合格指标表。 */
  function applySort(el){
    var tb = el.querySelector("[data-ar-tbl] tbody");
    if(!tb) return;
    var st = el.__arSort || (el.__arSort = {k:null, dir:0});
    var ths = el.querySelectorAll("[data-ar-tbl] thead th[data-k]");
    var i, j, list = [];
    for(i=0;i<ths.length;i++){
      var sp = ths[i].querySelector(".ar-sort");
      if(!sp) continue;
      var kk = ths[i].getAttribute("data-k");
      var on = (kk === st.k && st.dir);
      sp.textContent = on ? (st.dir === 1 ? "▲" : "▼") : "";
      sp.className = "ar-sort" + (on ? " on" : "");
    }
    var trs = tb.querySelectorAll("tr");
    for(i=0;i<trs.length;i++) list.push(trs[i]);
    if(!st.k || !st.dir){
      list.sort(function(a,b){
        return (Number(a.getAttribute("data-i"))||0) - (Number(b.getAttribute("data-i"))||0);
      });
    }else{
      var keys = [];
      for(i=0;i<list.length;i++){
        var kk2 = {};
        try{ kk2 = JSON.parse(list[i].getAttribute("data-k")||"{}"); }catch(e){ kk2 = {}; }
        keys.push(kk2);
      }
      var dir = st.dir === 1 ? 1 : -1;
      var idx = [], x;
      for(i=0;i<list.length;i++) idx.push(i);
      idx.sort(function(x1,y1){
        var c = cmpByKey(keys[x1], keys[y1], st.k, dir);
        if(c !== 0) return c;
        return x1 - y1;
      });
      var ordered = [];
      for(i=0;i<idx.length;i++) ordered.push(list[idx[i]]);
      list = ordered;
    }
    for(i=0;i<list.length;i++) tb.appendChild(list[i]);
  }
  function bindSort(el){
    var ths = el.querySelectorAll("[data-ar-tbl] thead th[data-k]");
    for(var i=0;i<ths.length;i++){
      ths[i].addEventListener("click", function(ev){
        ev.stopPropagation();
        var key = this.getAttribute("data-k");
        var st = el.__arSort || (el.__arSort = {k:null, dir:0});
        if(st.k !== key){ st.k = key; st.dir = 1; }
        else if(st.dir === 1){ st.dir = 2; }
        else { st.k = null; st.dir = 0; }
        applySort(el);
      });
    }
  }

  window.AREP = {
    renderBody: renderBody,
    /* 站点 FBA 库存卡内嵌：报告 KPI 条 */
    renderKpi: function(el, D){
      if(!el || !D) return;
      /* 指标区：动销/周转 KPI + 库龄占比目标，合成同一片网格 */
      el.innerHTML = kpiBlock(D, true);
    },
    /* 站点 FBA 库存卡内嵌：13 周五段图（hover 气泡带 7/30/90 天对标） */
    renderWeek: function(el, D){
      if(!el || !D) return;
      OWNER_MAP = (window.__SPUOWNER && Object.keys(window.__SPUOWNER).length) ? window.__SPUOWNER : (D.ownerMap || {});
      var series = (D.shopTrend || {}).series || [];
      el.innerHTML = weekHTML(D, false);
      el.__arSeries = series;
      bindWeekTip(el);
    },
    /* 站点 FBA 库存卡内嵌：库存判定分布 + SPU 明细表 + 合格指标 */
    renderDetail: function(el, D){
      if(!el || !D) return;
      OWNER_MAP = (window.__SPUOWNER && Object.keys(window.__SPUOWNER).length) ? window.__SPUOWNER : (D.ownerMap || {});
      el.innerHTML = detailHTML(D, "h3", "", true);
      el.__arJudge = null;
      el.__arAvail = "all";
      el.__arSort = {k:null, dir:0};
      bindJudge(el);
      bindAvail(el);
      bindSort(el);
      applyFilters(el);
    },
    /* 站点 FBA 库存卡内嵌：季节性备货提示（单店） */
    renderSeason: function(el, S){
      if(!el) return;
      el.innerHTML = seasonHTML(S);
      var w = el.querySelector("[data-ar-swin]");
      if(w && !w.__swinBound){
        w.__swinBound = 1;
        w.addEventListener("wheel", function(ev){
          if(Math.abs(ev.deltaY) > Math.abs(ev.deltaX)){
            ev.preventDefault();
            w.scrollLeft += ev.deltaY;
          }
        }, {passive:false});
      }
    },
    render: function(el, D, opt){
      if(!el || !D) return;
      var h = "";
      if((opt||{}).showHead !== false){
        h += '<h1>'+esc(D.name||"")+' · 库龄库存报告</h1>';
        h += '<div class="ar-meta">数据时点 '+esc(D.today||"—")+' ｜ 库存快照 '+esc(D.snapshotUpdatedAt||"—")
           + ' ｜ 动销窗口 近30天 '+esc((D.win30||[])[0]||"—")+' ~ '+esc((D.win30||[])[1]||"—")
           + '、近90天 '+esc((D.win90||[])[0]||"—")+' ~ '+esc((D.win90||[])[1]||"—")
           + '（分类账最后一天 '+esc(D.ledgerAsOf||"—")+'）｜ 在途 '+((D.kpi||{}).transitFbaCount||0)+' 票 / '
           + fn((D.kpi||{}).transitQty)+' 双</div>';
      }
      h += renderBody(D, opt);
      el.innerHTML = h;
      el.__arJudge = null;
      el.__arAvail = "all";
      el.__arSort = {k:null, dir:0};
      el.__arSeries = ((D.shopTrend||{}).series) || [];
      bindJudge(el);
      bindAvail(el);
      bindSort(el);
      bindWeekTip(el);
      applyFilters(el);
    },
    fmt: {n: fn, d: fd, p: fp, esc: esc}
  };
})();
