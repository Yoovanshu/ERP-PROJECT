"""The JavaScript the layout crawl runs inside every page (kept apart so layout.py stays short).

`PAGE_CHECK` returns one object: whether the page scrolls sideways and which boxes cause it, which cheap-to-find text boxes clip or overflow their
text, and which images did not load. It reads the page and changes nothing (except a quick scroll to the bottom and back, so lazy images load).
"""

PAGE_CHECK = r"""
() => {
  const doc = document.documentElement, vw = window.innerWidth;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0';
  };
  const short = (el) => {
    const parts = [];
    for (let n = el, i = 0; n && n.nodeType === 1 && i < 4; n = n.parentElement, i++) {
      let s = n.tagName.toLowerCase();
      if (n.id) { parts.unshift(s + '#' + n.id); break; }
      const cls = [...n.classList].slice(0, 2);
      if (cls.length) s += '.' + cls.join('.');
      parts.unshift(s);
      if (n === document.body) break;
    }
    return parts.join(' > ');
  };
  const fixedAncestor = (el) => {
    for (let n = el; n && n !== document.body; n = n.parentElement) if (getComputedStyle(n).position === 'fixed') return true;
    return false;
  };
  const clippingAncestor = (el, scrollsToo) => {
    for (let n = el.parentElement; n && n !== document.body && n !== doc; n = n.parentElement) {
      const o = getComputedStyle(n).overflowX;
      if (o === 'hidden' || o === 'clip' || (scrollsToo && (o === 'auto' || o === 'scroll'))) return n;
    }
    return null;
  };
  const out = {theme: doc.dataset.theme || '', scrollWidth: doc.scrollWidth, innerWidth: vw, over: [], clipped: [], images: [], lazy: 0};

  // 1. Sideways scrolling: the page is wider than the window. Name the outermost boxes that stick out on the right.
  if (doc.scrollWidth > vw) {
    const sticking = [];
    for (const el of document.body.querySelectorAll('*')) {
      const r = el.getBoundingClientRect();
      if ((r.width === 0 && r.height === 0) || r.right <= vw + 0.5 || fixedAncestor(el) || clippingAncestor(el, true)) continue;
      sticking.push(el);
    }
    const all = new Set(sticking);
    out.over = sticking.filter((el) => !all.has(el.parentElement)).slice(0, 5).map((el) => {
      const r = el.getBoundingClientRect();
      return {sel: short(el), right: Math.round(r.right), width: Math.round(r.width)};
    });
    if (!out.over.length) out.over = [{sel: 'html (no single box found: a transformed or positioned box)', right: doc.scrollWidth, width: doc.scrollWidth}];
  }

  // 2. Text that does not fit its box, in the places where a person notices at once: header, menus, sidebar, buttons, chips, table heads.
  const range = document.createRange();
  const candidates = document.querySelectorAll('header, header *, nav, nav *, aside, aside *, [role=menu], [role=menu] *, .menu, .menu *, .btn, .chip, .badge, button, th, summary, .tabs *');
  for (const el of candidates) {
    if (out.clipped.length >= 6) break;
    if (!visible(el) || el.closest('.sr-only, .visually-hidden, [hidden], [aria-hidden=true], dialog:not([open])')) continue;
    const own = [...el.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own.length) continue;
    const cs = getComputedStyle(el);
    if (cs.textOverflow === 'ellipsis' || (cs.webkitLineClamp && cs.webkitLineClamp !== 'none')) continue;  // shortening on purpose
    const box = el.getBoundingClientRect();
    let why = '';
    if ((cs.overflowX === 'hidden' || cs.overflowX === 'clip') && el.scrollWidth > el.clientWidth + 1) why = 'its own overflow hides the end of its text';
    for (const node of own) {
      if (why) break;
      range.selectNodeContents(node);
      const t = range.getBoundingClientRect();
      if (t.width === 0) continue;
      if (t.right > box.right + 1.5 || t.left < box.left - 1.5) { why = 'its text sticks out of its box'; break; }
      const parent = clippingAncestor(el, false);
      if (parent) {
        const p = parent.getBoundingClientRect();
        if (t.right > p.right + 1 || t.left < p.left - 1) { why = 'a parent (' + short(parent) + ') hides the end of its text'; break; }
      }
    }
    if (why) out.clipped.push({sel: short(el), why: why, text: (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40)});
  }

  // 3. Images that were asked for and did not arrive. A page that has lazy images is scrolled once so they are asked for.
  out.lazy = document.querySelectorAll('img[loading=lazy]').length;
  out.images = [...document.images]
    .filter((i) => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.getAttribute('src')) && !/\.svg(\?|#|$)/i.test(i.currentSrc || ''))
    .slice(0, 5).map((i) => i.currentSrc || i.src);
  return out;
}
"""

LOAD_LAZY = """
async () => {
  const lazy = document.querySelectorAll('img[loading=lazy]');
  if (!lazy.length) return 0;
  const before = window.scrollY;
  window.scrollTo(0, document.body.scrollHeight);
  await new Promise((resolve) => setTimeout(resolve, 150));
  window.scrollTo(0, before);
  return lazy.length;
}
"""

INSTALL_VIOLATION_LISTENER = """
window.addEventListener('securitypolicyviolation', function (e) {
  try { window.__reportViolation(JSON.stringify({directive: e.violatedDirective, blocked: e.blockedURI, source: e.sourceFile || '', line: e.lineNumber})); } catch (x) {}
}, true);
"""
