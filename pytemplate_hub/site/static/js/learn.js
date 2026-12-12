// Learn pages: replay each terminal session, and mark the section in view in "On this page".
//
// A session's lines are already real text in the page, so it reads, selects, and copies without
// this script. When a session scrolls into view, the script hides its lines, types each command,
// and then shows that command's output. Replay runs it again; during a run the same button skips
// to the end. With prefers-reduced-motion nothing moves. Text is set with textContent only, and
// lines are shown and hidden with classes; nothing here builds HTML from strings.

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const TYPE_MS = 32;
const TYPE_MAX_MS = 1300;
const AFTER_COMMAND_MS = 380;
const OUTPUT_LINE_MS = 45;
const AFTER_OUTPUT_MS = 650;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function initConsole(root) {
  const lines = Array.from(root.querySelectorAll(".ln"));
  const pre = root.querySelector("pre");
  const replay = root.querySelector("[data-replay]");
  if (lines.length === 0 || !replay) return;
  for (const line of lines) {
    const text = line.querySelector(".cmd-text");
    if (text) text.dataset.text = text.textContent ?? "";
  }

  let run = 0;

  // A session taller than its box scrolls inside it; keep the newest line in sight.
  function follow(line) {
    if (!pre || pre.scrollHeight <= pre.clientHeight) return;
    const bottom = line.offsetTop - pre.offsetTop + line.offsetHeight + 16;
    if (bottom > pre.scrollTop + pre.clientHeight) pre.scrollTop = bottom - pre.clientHeight;
  }

  function finish() {
    run += 1;
    root.classList.remove("playing");
    for (const line of lines) {
      line.classList.remove("wait", "typing");
      const text = line.querySelector(".cmd-text");
      if (text) text.textContent = text.dataset.text ?? "";
    }
    replay.textContent = "Replay";
    replay.setAttribute("aria-label", "Replay this terminal session");
  }

  async function play() {
    const mine = ++run;
    const current = () => mine === run;
    root.classList.add("playing");
    replay.hidden = false;
    replay.textContent = "Skip";
    replay.setAttribute("aria-label", "Skip to the end of this terminal session");
    for (const line of lines) line.classList.add("wait");
    if (pre) pre.scrollTop = 0;
    for (const line of lines) {
      if (!current()) return;
      const text = line.querySelector(".cmd-text");
      if (!text) {
        line.classList.remove("wait");
        follow(line);
        await sleep(OUTPUT_LINE_MS);
        continue;
      }
      const full = text.dataset.text ?? "";
      const step = Math.min(TYPE_MS, TYPE_MAX_MS / Math.max(full.length, 1));
      text.textContent = "";
      line.classList.remove("wait");
      line.classList.add("typing");
      follow(line);
      await sleep(AFTER_COMMAND_MS);
      for (let i = 1; i <= full.length; i += 1) {
        if (!current()) return;
        text.textContent = full.slice(0, i);
        await sleep(step);
      }
      await sleep(AFTER_COMMAND_MS);
      line.classList.remove("typing");
    }
    if (!current()) return;
    await sleep(AFTER_OUTPUT_MS);
    if (current()) finish();
  }

  replay.addEventListener("click", () => {
    if (root.classList.contains("playing")) finish();
    else play();
  });

  if (reduceMotion.matches || !("IntersectionObserver" in window)) {
    replay.hidden = false;
    return;
  }
  const observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        observer.disconnect();
        play();
      }
    },
    { threshold: 0.6 },
  );
  observer.observe(root);
}

function initToc() {
  const links = Array.from(document.querySelectorAll(".docs-toc a[href^='#']"));
  const sections = links
    .map((link) => document.getElementById(decodeURIComponent(link.hash.slice(1))))
    .filter((heading) => heading !== null);
  if (sections.length === 0 || !("IntersectionObserver" in window)) return;

  function mark() {
    // The current section is the last heading above the top quarter of the window.
    const line = window.innerHeight * 0.25;
    let index = 0;
    sections.forEach((heading, i) => {
      if (heading.getBoundingClientRect().top <= line) index = i;
    });
    const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
    if (atEnd) index = sections.length - 1;
    links.forEach((link, i) => {
      if (i === index) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  }

  let queued = false;
  window.addEventListener(
    "scroll",
    () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        mark();
      });
    },
    { passive: true },
  );
  mark();
}

document.querySelectorAll("[data-console]").forEach(initConsole);
initToc();
