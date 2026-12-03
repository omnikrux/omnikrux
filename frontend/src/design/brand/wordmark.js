// OmniKrux wordmark: starts (or restarts) the typing of every .okx-type on the page.
// Each name types exactly as wide as its text really is, so the cursor lands right after the last letter.
// Once typed, the name sizes itself freely again, so it keeps fitting when the window (and the font) changes size.

const typing = new Set();

// The real width of the text, measured without disturbing the running animation.
const textWidth = (el) => el.scrollWidth;

function finish(el) {
  el.classList.add("okx-done");
  typing.delete(el);
}

// A resize while a name is still typing: aim the typing at the new width.
let listening = false;
function listen() {
  if (listening) return;
  listening = true;
  window.addEventListener("resize", () => {
    for (const el of typing) el.style.setProperty("--okx-w", `${textWidth(el)}px`);
  });
}

export function startWordmark(root = document) {
  listen();
  root.querySelectorAll(".okx-type").forEach((el) => {
    el.classList.remove("okx-go", "okx-done");
    el.style.setProperty("--okx-w", `${textWidth(el)}px`);
    void el.offsetWidth; // restart the animation
    el.classList.add("okx-go");
    typing.add(el);
    if (!el._okxDone) {
      el._okxDone = (e) => {
        if (e.target === el && e.animationName === "okx-type") finish(el);
      };
      el.addEventListener("animationend", el._okxDone);
    }
  });
}

// Clears the typing again (for example before replaying an intro), so the name is hidden until startWordmark runs.
export function resetWordmark(root = document) {
  root.querySelectorAll(".okx-type").forEach((el) => {
    el.classList.remove("okx-go", "okx-done");
    typing.delete(el);
  });
}
