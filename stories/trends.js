// Shows the nearest day's value while the pointer is over a chart. The page reads fine
// without it: the same numbers are in the table under each chart.
for (const plot of document.querySelectorAll(".plot")) {
  const svg = plot.querySelector("svg");
  const spots = [...plot.querySelectorAll("circle")];
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  plot.append(tip);
  const clear = () => {
    tip.hidden = true;
    for (const s of spots) s.classList.remove("on");
  };
  plot.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const scale = box.width / svg.viewBox.baseVal.width;
    const at = (event.clientX - box.left) / scale;
    const near = spots.reduce((a, b) =>
      Math.abs(b.cx.baseVal.value - at) < Math.abs(a.cx.baseVal.value - at) ? b : a);
    clear();
    near.classList.add("on");
    tip.textContent = near.dataset.label;
    tip.hidden = false;
    const half = tip.offsetWidth / 2;
    const x = near.cx.baseVal.value * scale;
    tip.style.left = `${Math.max(half, Math.min(box.width - half, x))}px`;
    tip.style.top = `${near.cy.baseVal.value * scale}px`;
  });
  plot.addEventListener("pointerleave", clear);
}
