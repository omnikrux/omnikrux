import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { MailMessage } from "./api";
import s from "./EmailApp.module.css";

// the label for a blocked picture with no alt text: drawn as a background, so no script or network is needed
const BLOCKED_LABEL = encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="110" height="20"><text x="55" y="14" font-family="sans-serif" font-size="12" fill="#55556a" text-anchor="middle">Picture blocked</text></svg>');

/**
 * The safe HTML sits in a sandboxed frame without scripts: the server strips them, the policy below
 * blocks them, and the sandbox never allows them. Same-origin only lets this page read the frame's
 * height, so the whole mail shows in the reader with no scrollbar of its own.
 */

export function bodyDocument(html: string, origin: string, images: boolean): string {
  const img = `img-src data: ${origin}/api/email/${images ? " https: http:" : ""}`;
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; ${img}">`
    // a mail that sets its own background fills the frame: no white rim of our own around it
    + `<base target="_blank"><style>html{overflow-y:hidden}body{display:flow-root;margin:0;padding:${/bgcolor\s*=|background(-color)?\s*:/i.test(html) ? 0 : 12}px;font:14px/1.5 system-ui,sans-serif;color:#1b1b24;background:#fff;overflow-wrap:anywhere}img{max-width:100%;height:auto}`
    // a picture the server held back (it has no source) keeps its place: its own words, or a short label
    + `img:not([src]){display:inline-block;box-sizing:border-box;min-width:72px;min-height:28px;padding:4px 8px;border:1px dashed #9a9aa5;color:#55556a;font-size:12px}img:not([src]):not([alt]),img:not([src])[alt=""]{font-size:0;background:#f4f4f7 url("data:image/svg+xml,${BLOCKED_LABEL}") center/auto no-repeat}</style>${html}`;
}

const Frame = memo(function Frame({ message, images }: { message: MailMessage; images: boolean }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState<number | undefined>(undefined);
  useEffect(() => {
    const frame = ref.current;
    if (!frame) return;
    // the body's own height, not the frame's: the frame may be stretched to the bottom of the reader
    const measure = () => {
      const doc = frame.contentDocument;
      if (!doc?.body) return;
      const root = doc.documentElement;
      // a wide mail gets a sideways scrollbar, which would cover its last line
      const bar = root.scrollWidth > root.clientWidth ? (frame.contentWindow?.innerHeight ?? 0) - root.clientHeight : 0;
      setHeight(doc.body.offsetHeight + bar);
    };
    const seen = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    seen?.observe(frame);  // a narrower reader makes the text taller
    frame.addEventListener("load", measure);
    return () => { seen?.disconnect(); frame.removeEventListener("load", measure); };
  }, []);
  // built once per message, not on every render of the app
  const srcDoc = useMemo(() => bodyDocument(message.html ?? "", window.location.origin, images), [message.html, images]);
  return (
    <iframe ref={ref} title={`Message from ${message.from_name || message.from_addr}`} className={s.frame} style={height ? { height } : undefined}
      sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" referrerPolicy="no-referrer"
      srcDoc={srcDoc} />
  );
});

export const MessageBody = memo(function MessageBody({ message, imagesShown, onShowImages }: { message: MailMessage; imagesShown: boolean; onShowImages(id: string): void }) {
  return (
    <div className={s.body}>
      {message.blocked_images > 0 && !imagesShown && (
        <p className={s.imageNote} role="status">
          {message.blocked_images} {message.blocked_images === 1 ? "image" : "images"} blocked to protect your privacy.{" "}
          <button type="button" className={s.link} onClick={() => onShowImages(message.message_id)}>Show images</button>
        </p>
      )}
      {message.html !== null ? <Frame message={message} images={imagesShown} /> : <pre className={s.plain}>{message.text ?? ""}</pre>}
    </div>
  );
});
