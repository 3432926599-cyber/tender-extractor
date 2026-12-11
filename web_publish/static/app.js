/* 前端逻辑：上传页调用 /api/parse，结果页消费 sessionStorage 中的解析结果。 */

/* ============ 工具函数 ============ */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(str) {
  return String(str).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function statusBadge(st) {
  if (st === 'verified') return ' <span class="v-badge v-ok" title="AI 已定位，原文证据逐字核验通过">已锚定</span>';
  if (st === 'needs_review') return ' <span class="v-badge v-warn" title="数值或逻辑存疑，请人工裁决">待复核</span>';
  if (st === 'not_found') return ' <span class="v-badge v-mute" title="AI 未在本文件中定位到该字段，请人工填写">未找到</span>';
  if (st === 'unverified') return ' <span class="v-badge v-mute" title="尚未校验">未校验</span>';
  return '';
}

function toast(message, type = 'success') {
  const stack = $('#toastStack');
  if (!stack) return;
  const el = document.createElement('div');
  el.className = 'toast' + (type === 'error' ? ' toast--error' : '');
  el.innerHTML = '<span class="toast-dot"></span><span>' + esc(message) + '</span>';
  stack.appendChild(el);
  setTimeout(() => {
    el.classList.add('toast--out');
    setTimeout(() => el.remove(), 220);
  }, 2500);
}

function initReveal() {
  const items = $$('.reveal');
  if (!('IntersectionObserver' in window)) {
    items.forEach(el => el.classList.add('reveal--visible'));
    return;
  }
  const io = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        entry.target.classList.add('reveal--visible');
        io.unobserve(entry.target);
      }
    });
  }, { threshold: 0.05 });
  items.forEach(el => io.observe(el));
  setTimeout(() => {
    items.forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.top < window.innerHeight) el.classList.add('reveal--visible');
    });
  }, 50);
}

function loadData() {
  try {
    const raw = sessionStorage.getItem('tenderParseResult');
    if (raw) return JSON.parse(raw);
  } catch (e) { /* ignore */ }
  // 绝不在结果页展示假数据：直接打开 result.html 时回到上传页
  return null;
}

/* ============ 上传页 ============ */
function initUploadPage() {
  const zone = $('#dropzone');
  const input = $('#fileInput');
  const status = $('#status');
  const statusText = $('#statusText');
  if (!zone) return;

  // 线上版服务端内置 Key：隐藏填写面板，访问者无需配置即可上传。
  // 缓存为 Promise，上传前等待，避免"用户先选文件、配置还没回来"的竞态。
  const configReady = fetch('/api/config').then(r => r.ok ? r.json() : {}).then(cfg => {
    if (cfg && cfg.serverKeyConfigured) {
      window.__serverKeyConfigured = true;
      const panel = $('#aiPanel');
      if (panel) panel.hidden = true;
      const dropSub = $('.drop-sub');
      if (dropSub) dropSub.textContent = '已配置 AI 服务 · 直接上传即可';
      if (cfg.baseUrl) { const el = $('#aiBaseUrl'); if (el) el.value = cfg.baseUrl; }
      if (cfg.model) { const el = $('#aiModel'); if (el) el.value = cfg.model; }
    }
  }).catch(() => { /* 本地版无该接口时保持原样 */ });

  zone.addEventListener('click', () => { if (!zone.classList.contains('is-busy')) input.click(); });
  zone.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!zone.classList.contains('is-busy')) input.click(); }
  });
  input.addEventListener('change', () => { if (input.files[0]) handleFile(input.files[0]); });

  ['dragenter', 'dragover'].forEach(evt => zone.addEventListener(evt, e => {
    e.preventDefault(); e.stopPropagation(); zone.classList.add('is-dragover');
  }));
  ['dragleave', 'drop'].forEach(evt => zone.addEventListener(evt, e => {
    e.preventDefault();
    if (evt === 'dragleave' && zone.contains(e.relatedTarget)) return;
    zone.classList.remove('is-dragover');
  }));
  zone.addEventListener('drop', e => {
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) handleFile(file);
  });

  function handleFile(file) {
    configReady.then(() => doParse(file));
  }

  function doParse(file) {
    const ok = /\.docx$/i.test(file.name);
    if (!ok) { toast('仅支持 .docx 文件', 'error'); return; }
    // AI 主导架构：服务端可能已内置 Key（线上版），此时前端无需填写
    const apiKey = (document.getElementById('aiApiKey').value || '').trim();
    const serverHasKey = window.__serverKeyConfigured === true;
    if (!apiKey && !serverHasKey) {
      toast('内置 AI 服务不可用，请在「高级设置（可选）」中填写 API Key', 'error');
      const panel = document.querySelector('.ai-panel');
      if (panel) {
        panel.setAttribute('open', '');
        panel.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
      document.getElementById('aiApiKey').focus();
      return;
    }
    zone.classList.add('is-busy');
    status.hidden = false;
    // 阶段进度：让等待可感知（复用现有 spinner/骨架屏，不新增样式或颜色）
    const STAGES = ['读取文档结构', 'AI 语义抽取（全文分批）', '逐字核验原文证据', '生成邮件正文'];
    let stageIdx = 0;
    const renderStage = () => { statusText.textContent = '正在解析 ' + file.name + ' · ' + STAGES[stageIdx] + '…'; };
    renderStage();
    const stageTimer = setInterval(() => {
      stageIdx = Math.min(stageIdx + 1, STAGES.length - 1);
      renderStage();
    }, 1800);
    const fd = new FormData();
    fd.append('file', file);
    fd.append('aiEnabled', 'true');
    fd.append('aiBaseUrl', (document.getElementById('aiBaseUrl').value || '').trim());
    fd.append('aiApiKey', apiKey);
    fd.append('aiModel', (document.getElementById('aiModel').value || '').trim());
    fetch('/api/parse', { method: 'POST', body: fd })
      .then(r => { if (!r.ok) return r.json().then(e => { throw new Error(e.detail || 'parse failed'); }); return r.json(); })
      .then(data => {
        clearInterval(stageTimer);
        sessionStorage.setItem('tenderParseResult', JSON.stringify(data));
        location.href = 'result.html';
      })
      .catch(err => {
        clearInterval(stageTimer);
        status.hidden = true;
        zone.classList.remove('is-busy');
        toast('解析失败：' + (err.message || '请重试'), 'error');
      });
  }
}

/* ============ 展示页 ============ */
function initResultPage(data) {
  if (!data || !Array.isArray(data.fields)) {
    location.replace('index.html');
    return;
  }
  $('#fileName').textContent = data.fileName || '招标文件';
  // 顶栏突出"已锚定/总数"，比单纯字段数更贴合用户关心的准确率
  const verifiedCount = data.fields.filter(f => (f.verification || 'unverified') === 'verified').length;
  $('#fieldCount').textContent = verifiedCount + '/' + data.fields.length + ' 已锚定';

  /* 运行模式横幅：明确说明 AI 主导 + 逐字锚定 */
  const banner = $('#modeBanner');
  if (banner) {
    const aiPrimary = data.mode === 'ai_primary';
    const issues = data.consistencyIssues || [];
    const review = data.reviewCount || 0;
    banner.className = 'mode-banner ' + (aiPrimary ? 'mode-banner--ok' : 'mode-banner--warn');
    const allClear = aiPrimary && review === 0;
    banner.innerHTML =
      '<div class="mode-banner-title">' + (allClear ? '全部字段已锚定 · 待复核 0' : aiPrimary ? 'AI 主导抽取 · 逐字锚定' : '旧模式结果 · 请重新解析') + '</div>' +
      '<div class="mode-banner-note">' + esc(data.modeNote || (aiPrimary ? '' : '当前结果为旧架构产出，建议填写 Key 后重新解析。')) + '</div>' +
      (issues.length ? '<div class="mode-banner-issues">一致性提醒：' + issues.map(esc).join('；') + '</div>' : '') +
      (review ? '<div class="mode-banner-review">待复核字段：' + review + ' 个（正文中以红色波浪线标出）</div>' : '') +
      (allClear ? '<div class="mode-banner-clear">所有字段均已通过原文证据核验，可直接复制使用。</div>' : '');
    banner.hidden = false;
  }

  // 批注版标书下载：base64 → Blob，服务端不留文件
  const annoBtn = $('#downloadAnnoBtn');
  if (data.annotatedDoc) {
    annoBtn.hidden = false;
    annoBtn.setAttribute('title', '下载带批注的标书副本，原始文件未改动，共 ' + (data.annotatedCount || 0) + ' 条批注');
    annoBtn.addEventListener('click', () => {
      try {
        const bin = atob(data.annotatedDoc);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = data.annotatedName || '标书_批注版.docx';
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast('批注版标书已下载 · ' + (data.annotatedCount || 0) + ' 条批注');
      } catch (err) {
        toast('下载失败：' + (err.message || '请重试'), 'error');
      }
    });
  }

  const byId = Object.fromEntries(data.fields.map(f => [f.id, f]));
  const allSources = [
    ...data.fields.map(f => ({ id: f.id, key: f.key, source: f.source, ai: !!f.aiAssisted,
      verification: f.verification || 'unverified', reviewReason: f.reviewReason || '',
      aiValue: f.aiValue || '' })),
    ...data.objectiveItems.map(i => ({ id: i.id, key: i.name, source: i.source, verification: '' }))
  ];
  const sourceById = Object.fromEntries(allSources.map(s => [s.id, s]));

  /* 正文模板：蓝字为可溯源字段，橙字（虚线）为人工判断字段 */
  const F = id => {
    const f = byId[id];
    const st = f ? (f.verification || 'unverified') : 'unverified';
    const review = st === 'needs_review';
    const tip = review ? ('待复核：' + (f.reviewReason || '数值或逻辑存疑'))
      : st === 'verified' ? 'AI 已定位且原文证据逐字核验通过，点击查看来源'
      : st === 'not_found' ? 'AI 未在本文件中定位到，请人工填写'
      : '点击查看来源';
    return `<span class="field-ref${review ? ' field-review' : ''}" data-id="${id}" title="${esc(tip)}">${esc(f ? f.value : '')}</span>`;
  };
  $('#mailBody').innerHTML = `
    <p class="mail-greeting">唐总好，</p>
    <h2>一、项目基本情况</h2>
    <p>采购内容：${F('purchase')}</p>
    <p>中标家数：${F('winners')}</p>
    <p>开标时间：${F('bidOpen')}</p>
    <p>项目预算：${F('budget')}</p>
    <p>最高限价：${F('ceiling')}</p>
    <p>结算周期：${F('settlement')}</p>
    <p>投标保证金：${F('deposit')}</p>
    <h2>二、评标规则</h2>
    <p>${F('scoring')}。其中，商务及技术部分包含较大比例的主观评分，现阶段主要针对客观评分项进行评估。</p>
    <h2>三、我方初步评估情况</h2>
    <p>目前已识别的客观评分项预计存在<span class="field-ref" data-id="__eval__" id="inlineScore">0</span> 分扣分风险，请逐项确认下方评分项后核对。</p>
    <p>具体内容详见下方「客观评分项确认」，请逐项勾选后核对正文分值。</p>
    <h2>四、价格评分规则</h2>
    <p>${F('priceRule')}</p>
    <h2>五、初步评估结论</h2>
    <p id="conclusionScore" contenteditable="false"></p>
    ${data.conclusions.map(c => `<p><span class="field-manual" contenteditable="true">${esc(c)}</span></p>`).join('')}
    <p style="margin-top:16px">以上为目前招标文件的初步评估情况，供领导参考。</p>
  `;

  /* 来源卡片 */
  const renderSources = () => {
    $('#srcCount').textContent = allSources.length + ' 条';
    $('#sourceList').innerHTML = allSources.map(s => `
      <div class="src-card${s.verification === 'needs_review' ? ' is-review' : ''}" data-id="${esc(s.id)}" tabindex="0" role="button" aria-label="定位到${esc(s.key)}">
        <div class="src-key">${esc(s.key)}${statusBadge(s.verification)}${s.ai ? ' <span class="ai-badge" title="该字段由 AI 语义抽取，原文证据已逐字核验">AI抽取</span>' : ''}</div>
        <div class="src-loc">${esc(s.source.chapter)} · 第 ${s.source.para} 段</div>
        <div class="src-quote">${esc(s.source.quote)}</div>
        ${s.reviewReason ? `<div class="src-reason">${esc(s.reviewReason)}</div>` : ''}
      </div>
    `).join('');
  };
  renderSources();

  /* 评估区 */
  const evalBox = $('#evaluation');
  evalBox.hidden = false;
  $('#evalRows').innerHTML = data.objectiveItems.map(item => `
    <div class="eval-row" data-id="${esc(item.id)}">
      <div class="eval-name">${esc(item.name)}<span class="score-tag">${item.score} 分</span></div>
      <div class="eval-states" role="group" aria-label="${esc(item.name)}状态">
        ${[['pass','满足'],['fail','不满足'],['todo','待确认']].map(([v, label]) =>
          `<button class="eval-state${item.state === v ? ' is-on' : ''}" type="button" data-state="${v}" data-id="${esc(item.id)}">${label}</button>`
        ).join('')}
      </div>
    </div>
  `).join('');

  /* 初步评分结论：由客观评分项勾选结果动态生成，未满足项逐条列出扣分 */
  const renderConclusion = () => {
    const el = $('#conclusionScore');
    if (!el) return;
    const items = data.objectiveItems;
    const fails = items.filter(i => i.state === 'fail');
    const decided = items.filter(i => i.state === 'pass' || i.state === 'fail');
    const total = items.length;
    const sum = fails.reduce((s, i) => s + i.score, 0);
    if (fails.length) {
      const detail = fails.map(i => `${i.name} 扣${i.score}分`).join('、');
      el.textContent = `客观评分项共 ${total} 项，其中 ${fails.length} 项未满足、预计扣 ${sum} 分（明细：${detail}）。`;
    } else if (!decided.length) {
      el.textContent = '请逐项确认下方客观评分项，以生成初步评分结论。';
    } else if (decided.length < total) {
      el.textContent = `已确认的客观评分项均满足，仍有 ${total - decided.length} 项待确认，暂未发现客观扣分风险。`;
    } else {
      el.textContent = `客观评分项共 ${total} 项均已满足，预计无客观扣分风险。`;
    }
  };

  const recalc = () => {
    const total = data.objectiveItems.reduce((sum, i) => sum + (i.state === 'fail' ? i.score : 0), 0);
    $('#evalScore').textContent = total;
    $('#inlineScore').textContent = total;
    renderConclusion();
  };
  recalc();

  /* 左右联动：点字段 → 高亮来源；点来源 → 高亮字段并滚动 */
  const activate = (id, from) => {
    $$('.field-ref, .src-card').forEach(el => el.classList.toggle('is-active', el.dataset.id === id));
    if (from === 'field') {
      const card = $(`.src-card[data-id="${CSS.escape(id)}"]`);
      if (card) card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } else {
      const field = $(`.field-ref[data-id="${CSS.escape(id)}"]`);
      if (field) field.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  };

  $('#mailBody').addEventListener('click', e => {
    const ref = e.target.closest('.field-ref');
    if (ref && ref.dataset.id !== '__eval__') activate(ref.dataset.id, 'field');
  });

  $('#sourceList').addEventListener('click', e => {
    const card = e.target.closest('.src-card');
    if (card) activate(card.dataset.id, 'source');
  });
  $('#sourceList').addEventListener('keydown', e => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('src-card')) {
      e.preventDefault(); activate(e.target.dataset.id, 'source');
    }
  });

  /* 评估勾选 */
  $('#evalRows').addEventListener('click', e => {
    const btn = e.target.closest('.eval-state');
    if (!btn) return;
    const item = data.objectiveItems.find(i => i.id === btn.dataset.id);
    if (!item) return;
    item.state = btn.dataset.state;
    $$('.eval-state', btn.closest('.eval-row')).forEach(b => b.classList.toggle('is-on', b === btn));
    recalc();
  });

  /* 一键复制干净正文（去掉标注 class，不复制来源与勾选区） */
  $('#copyBtn').addEventListener('click', async () => {
    const clone = $('#mailBody').cloneNode(true);
    clone.querySelectorAll('.field-ref').forEach(el => {
      const text = document.createTextNode(el.textContent);
      el.replaceWith(text);
    });
    clone.querySelectorAll('.field-manual').forEach(el => {
      const text = document.createTextNode(el.textContent);
      el.replaceWith(text);
    });
    // innerText 依赖布局：未挂载的 clone 会退化成 textContent，丢失所有段落换行。
    // 临时挂到文档外（visibility:hidden 仍参与布局），读完立即移除。
    clone.style.cssText = 'position:absolute;left:-99999px;top:0;width:600px;visibility:hidden;';
    document.body.appendChild(clone);
    let rawText = '';
    try {
      rawText = clone.innerText || clone.textContent || '';
    } finally {
      clone.remove();
    }
    const text = rawText.replace(/\n{3,}/g, '\n\n').trim();
    try {
      await navigator.clipboard.writeText(text);
      toast('邮件正文已复制');
    } catch (err) {
      const ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      document.execCommand('copy'); ta.remove();
      toast('邮件正文已复制');
    }
  });

  $('#backBtn').addEventListener('click', () => {
    // 清理会话结果，避免刷新 result.html 或返回时看到上一次的旧数据
    sessionStorage.removeItem('tenderParseResult');
    location.href = 'index.html';
  });
}

/* ============ 启动 ============ */
document.addEventListener('DOMContentLoaded', () => {
  initReveal();
  if (document.body.classList.contains('page-upload')) initUploadPage();
  if (document.body.classList.contains('page-result')) initResultPage(loadData());
});
