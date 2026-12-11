(() => {
  const main = document.getElementById("spb1Main");
  const caret = document.getElementById("spb1Caret");
  const menu = document.getElementById("spb1Menu");
  const msg = document.getElementById("spb1Msg");
  caret?.addEventListener("click", () => { menu.hidden = !menu.hidden; });
  main?.addEventListener("click", () => { if (msg) msg.textContent = `✓ 已执行：${main.textContent}`; });
  menu?.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    main.textContent = b.dataset.a;
    menu.hidden = true;
    if (msg) msg.textContent = `已切换默认动作为「${b.dataset.a}」`;
  }));
})();
