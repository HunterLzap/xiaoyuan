(() => {
  const btn = document.getElementById("dd1Btn");
  const menu = document.getElementById("dd1Menu");
  const out = document.getElementById("dd1Out");
  btn?.addEventListener("click", () => { menu.hidden = !menu.hidden; });
  menu?.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    if (out) out.textContent = `✓ 已点击：${b.dataset.a}`;
  }));
})();
