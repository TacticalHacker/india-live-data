/* Behaviour for the "Air quality today" page. page.py puts this file inside the page.

   The page already holds every sentence, table and dot; this adds picking a station,
   the drifting specks, sorting and filtering. Names come from the feed, so they only
   ever go in through textContent. */
(() => {
  const $ = (id) => document.getElementById(id);
  const data = JSON.parse($("data").textContent);
  const stations = data.stations;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const FIRST_ROWS = 12;
  const EDGES = [0, ...data.edges];  // where CPCB's bands end

  const whole = (v) => Math.round(v).toLocaleString("en-IN");
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  // -- The specks: one for each AQI point, drifting slowly ------------------------------
  const air = (() => {
    const canvas = $("w-air"), ctx = canvas.getContext("2d");
    const specks = [];
    let want = 0, w = 0, h = 0, last = 0, frame = 0, seen = true, colour = "", settled = 0;

    const make = () => ({
      x: Math.random(), y: Math.random(), r: 1.3 + Math.random() ** 2 * 2.7,
      vx: (Math.random() - .5) * 9, vy: (Math.random() - .5) * 6,
      turn: Math.random() * 6.28, a: 0, gone: false,
    });

    function draw(dt) {
      const still = calm.matches;
      ctx.clearRect(0, 0, w, h);
      // Read the colour only while it is changing: after a pick or a theme change.
      if (performance.now() < settled) colour = getComputedStyle(canvas).color;
      ctx.fillStyle = colour;
      for (let i = specks.length - 1; i >= 0; i--) {
        const s = specks[i];
        s.a = still ? (s.gone ? 0 : 1) : Math.max(0, Math.min(1, s.a + (s.gone ? -dt : dt) * 2.4));
        if (s.gone && s.a === 0) { specks.splice(i, 1); continue; }
        if (!still) {
          s.turn += dt * .7;
          s.x = (s.x + (s.vx + Math.cos(s.turn) * 5) * dt / w + 1) % 1;
          s.y = (s.y + (s.vy + Math.sin(s.turn) * 5) * dt / h + 1) % 1;
        }
        ctx.globalAlpha = s.a * (.3 + s.r * .13);
        ctx.beginPath();
        ctx.arc(s.x * w, s.y * h, s.r, 0, 6.2832);
        ctx.fill();
      }
    }
    function tick(now) {
      const dt = Math.min(.05, (now - last) / 1000);
      last = now;
      draw(dt);
      frame = seen && !document.hidden && !calm.matches ? requestAnimationFrame(tick) : 0;
    }
    function wake() {
      if (!w || !h) return;
      settled = performance.now() + 700;
      if (calm.matches) { draw(0); return; }
      if (!frame) { last = performance.now(); frame = requestAnimationFrame(tick); }
    }
    new ResizeObserver(() => {
      const scale = devicePixelRatio || 1;
      w = canvas.clientWidth; h = canvas.clientHeight;
      canvas.width = w * scale; canvas.height = h * scale;
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      wake();
    }).observe(canvas);
    new IntersectionObserver(([entry]) => { seen = entry.isIntersecting; if (seen) wake(); }).observe(canvas);
    document.addEventListener("visibilitychange", wake);
    calm.addEventListener("change", wake);
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", wake);

    return (count) => {
      want = Math.max(0, Math.min(500, Math.round(count)));
      const live = specks.filter((s) => !s.gone);
      for (let i = live.length; i < want; i++) specks.push(make());
      for (let i = want; i < live.length; i++) live[i].gone = true;
      wake();
    };
  })();

  // -- Picking a station ------------------------------------------------------------------
  const box = $("window"), table = $("stations"), body = table.tBodies[0];
  const rows = new Map([...body.rows].map((tr) => [+tr.dataset.i, tr]));
  const svg = document.querySelector("#scale svg");
  const dots = new Map([...svg.querySelectorAll("circle")].map((c) => [+c.dataset.i, c]));
  let picked = -1, counter = 0, cameFrom = null;

  function countTo(node, to) {
    cancelAnimationFrame(counter);
    const from = +node.dataset.v || 0, start = performance.now();
    node.dataset.v = to;
    if (calm.matches || from === to) { node.textContent = whole(to); return; }
    const step = (now) => {
      const t = Math.min(1, (now - start) / 420), eased = 1 - (1 - t) ** 4;
      node.textContent = whole(from + (to - from) * eased);
      if (t < 1) counter = requestAnimationFrame(step);
    };
    counter = requestAnimationFrame(step);
  }

  function pick(i) {
    if (i === picked) return;
    rows.get(picked)?.classList.remove("on");
    dots.get(picked)?.classList.remove("on");
    picked = i;
    const s = stations[i], hasAqi = s.aqi !== null;
    rows.get(i).classList.add("on");
    const dot = dots.get(i);
    if (dot) { dot.classList.add("on"); dot.parentNode.append(dot); }  // draw it on top

    box.dataset.band = s.band;
    $("w-name").textContent = s.name;
    $("w-place").textContent = s.place;
    const big = $("w-aqi");
    big.classList.toggle("none", !hasAqi);
    if (hasAqi) countTo(big, s.aqi);
    else { cancelAnimationFrame(counter); big.dataset.v = 0; big.textContent = "No AQI"; }
    $("w-band").textContent = s.band;
    $("w-meaning").textContent = hasAqi ? data.meaning[s.band]
      : "CPCB needs 3 pollutants, including PM2.5 or PM10, to give a station an AQI.";
    $("w-mix").replaceChildren(...s.mix.map(([name, value, band], n) => {
      const tr = el("tr", n === 0 && hasAqi ? "main" : "");
      const th = el("th", "", name);
      th.scope = "row";
      const cell = el("td", "bar-cell"), bar = el("span", "bar");
      bar.dataset.band = band;
      bar.style.width = Math.min(100, 100 * value / data.top) + "%";
      cell.append(bar);
      tr.append(th, el("td", "num", whole(value)), cell);
      return tr;
    }));
    $("w-note").hidden = !hasAqi;
    air(hasAqi ? s.aqi : 0);
    svg.setAttribute("aria-valuenow", Math.max(0, order.indexOf(i)) + 1);
    svg.setAttribute("aria-valuetext", `${s.name}, ${hasAqi ? whole(s.aqi) + ", " + s.band : "no AQI"}`);
  }

  // On a phone the window sits above the list, so go up to it and offer the way back.
  function pickAndShow(i, from) {
    pick(i);
    if (getComputedStyle(box).position === "sticky") return;
    cameFrom = from;
    $("w-back").classList.add("ready");
    box.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "start" });
  }
  $("w-back").addEventListener("click", () => {
    if (!cameFrom) return;
    cameFrom.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "center" });
    cameFrom.focus({ preventScroll: true });
    $("w-back").classList.remove("ready");
  });

  // -- The scale ----------------------------------------------------------------------------
  const order = [...dots.keys()].sort((a, b) => stations[a].aqi - stations[b].aqi);
  const spots = new Map();
  const radius = dots.size <= 60 ? 6.5 : dots.size <= 200 ? 5 : 4;

  // Pile the dots in columns. Columns are cut per band, so no dot crosses a band's edge.
  function stack() {
    const width = svg.clientWidth, gap = radius * 2 + 1, piles = new Map();
    let tallest = 0;
    for (const i of order) {
      const aqi = Math.min(stations[i].aqi, 500);
      const b = Math.max(1, EDGES.findIndex((edge) => aqi <= edge)), low = EDGES[b - 1], span = EDGES[b] - low;
      const columns = Math.max(1, Math.floor(span / 500 * width / gap));
      const column = Math.min(columns - 1, Math.floor((aqi - low) / span * columns));
      const x = (low + (column + .5) / columns * span) / 500 * width, key = b + ":" + column;
      const y = (piles.get(key) || 0) * gap;
      piles.set(key, (piles.get(key) || 0) + 1);
      spots.set(i, { x, y });
      tallest = Math.max(tallest, y);
    }
    const axis = Math.max(84, tallest + radius * 2 + 22);
    svg.style.height = axis + 34 + "px";
    svg.querySelector(".axis").setAttribute("transform", `translate(0 ${axis})`);
    for (const [i, p] of spots) {
      p.y = axis - radius - 5 - p.y;
      dots.get(i).setAttribute("cx", p.x);
      dots.get(i).setAttribute("cy", p.y);
      dots.get(i).setAttribute("r", radius);
    }
  }
  stack();
  new ResizeObserver(stack).observe(svg);

  const tip = el("div", "tip"), tipValue = el("strong"), tipName = el("span");
  tip.append(tipValue, tipName);
  tip.hidden = true;
  svg.after(tip);
  const nearest = (event) => {
    const at = svg.getBoundingClientRect(), x = event.clientX - at.left, y = event.clientY - at.top;
    let best = null, reach = 26;
    for (const [i, p] of spots) {
      if (dots.get(i).classList.contains("off")) continue;
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < reach) { reach = d; best = i; }
    }
    return best;
  };
  function showTip(i) {
    tip.hidden = i === null;
    if (i === null) return;
    const s = stations[i], p = spots.get(i);
    tipValue.textContent = `${whole(s.aqi)} ${s.band}`;
    tipName.textContent = `${s.name}. Main pollutant: ${s.mix[0][0]}`;
    const room = svg.clientWidth - tip.offsetWidth;
    tip.style.left = Math.max(0, Math.min(room, p.x - tip.offsetWidth / 2)) + "px";
    tip.style.top = p.y - radius - 10 - tip.offsetHeight + "px";
  }
  svg.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") showTip(nearest(e)); });
  svg.addEventListener("pointerleave", () => showTip(null));
  svg.addEventListener("click", (e) => { const i = nearest(e); if (i !== null) pickAndShow(i, svg); });

  // One tab stop for the whole scale: arrow keys step through the stations by AQI.
  for (const [name, value] of Object.entries({
    role: "slider", tabindex: 0, "aria-label": "Station by AQI", "aria-valuemin": 1, "aria-valuemax": order.length,
  })) svg.setAttribute(name, value);
  svg.addEventListener("keydown", (e) => {
    const on = order.filter((i) => !dots.get(i).classList.contains("off")), at = on.indexOf(picked);
    const to = { ArrowRight: at + 1, ArrowUp: at + 1, ArrowLeft: at - 1, ArrowDown: at - 1, Home: 0, End: on.length - 1 }[e.key];
    if (to === undefined || !on.length) return;
    e.preventDefault();
    const i = on[Math.max(0, Math.min(on.length - 1, to))];
    pick(i);
    showTip(i);
  });
  svg.addEventListener("blur", () => showTip(null));

  // -- Finding and sorting ------------------------------------------------------------------
  const text = $("f-text"), state = $("f-state"), chips = [...document.querySelectorAll(".chip")];
  const haystack = stations.map((s) => `${s.name} ${s.place}`.toLowerCase());
  let band = null, all = false;

  function filter() {
    const words = text.value.toLowerCase().split(/\s+/).filter(Boolean);
    const fits = (i) => (band === null || stations[i].band === band)
      && (!state || !state.value || stations[i].state === state.value)
      && words.every((word) => haystack[i].includes(word));
    const narrowed = words.length > 0 || band !== null || Boolean(state && state.value);
    let found = 0;
    for (const tr of body.rows) {
      const i = +tr.dataset.i, ok = fits(i);
      if (ok) found++;
      tr.hidden = !ok || (!all && found > FIRST_ROWS);
      dots.get(i)?.classList.toggle("off", !ok);
    }
    for (const chip of chips) chip.setAttribute("aria-pressed", chip.dataset.band === band);
    $("count").textContent = narrowed ? `${whole(found)} of ${whole(stations.length)} stations` : `${whole(stations.length)} stations`;
    $("empty").hidden = found > 0;
    table.hidden = found === 0;
    $("more").hidden = all || found <= FIRST_ROWS;
    $("more").textContent = `Show all ${whole(found)} stations`;
    showTip(null);
  }
  text.addEventListener("input", filter);
  state?.addEventListener("change", filter);
  for (const chip of chips) {
    chip.addEventListener("click", () => { band = band === chip.dataset.band ? null : chip.dataset.band; filter(); });
  }
  $("more").addEventListener("click", () => { all = true; filter(); });
  $("clear").addEventListener("click", () => {
    text.value = ""; band = null;
    if (state) state.value = "";
    filter();
    text.focus();
  });

  for (const button of table.querySelectorAll(".sort")) {
    button.addEventListener("click", () => {
      const head = button.closest("th"), byName = button.dataset.key === "name";
      const now = head.getAttribute("aria-sort");
      const up = now ? now === "descending" : byName;  // names start at A, AQI at the worst
      table.querySelectorAll("[aria-sort]").forEach((th) => th.removeAttribute("aria-sort"));
      head.setAttribute("aria-sort", up ? "ascending" : "descending");
      const way = up ? 1 : -1;
      body.append(...[...body.rows].sort((a, b) => {
        const s = stations[a.dataset.i], t = stations[b.dataset.i];
        if (byName) return way * s.name.localeCompare(t.name);
        if (s.aqi === null || t.aqi === null) return (s.aqi === null) - (t.aqi === null);  // no AQI: last
        return way * (s.aqi - t.aqi);
      }));
      filter();
    });
  }
  body.addEventListener("click", (e) => {
    const tr = e.target.closest("tr");
    if (tr && !String(getSelection())) pickAndShow(+tr.dataset.i, tr.querySelector(".pick"));
  });

  $("w-aqi").dataset.v = stations[0].aqi;  // the page arrives showing the worst station
  pick(0);
  filter();
})();
