import type { MailMessage } from "./api";
import s from "./EmailApp.module.css";

/**
 * The safe HTML sits in a sandboxed frame: no scripts, no same-origin, so it cannot touch this page.
 * shortcut: the frame has a fixed height (a sandboxed frame cannot be measured), upgrade by having
 * the server send the rendered height.
 */
export function bodyDocument(html: string, origin: string, images: boolean): string {
  const img = `img-src data: ${origin}/api/email/${images ? " https: http:" : ""}`;
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; ${img}">`
    + `<base target="_blank"><style>body{margin:0;padding:12px;font:14px/1.5 system-ui,sans-serif;color:#1b1b24;background:#fff;overflow-wrap:anywhere}img{max-width:100%;height:auto}</style>${html}`;
}

export function MessageBody({ message, imagesShown, onShowImages }: { message: MailMessage; imagesShown: boolean; onShowImages(id: string): void }) {
  return (
    <div className={s.body}>
      {message.blocked_images > 0 && !imagesShown && (
        <p className={s.imageNote} role="status">
          {message.blocked_images} {message.blocked_images === 1 ? "image" : "images"} blocked to protect your privacy.{" "}
          <button type="button" className={s.link} onClick={() => onShowImages(message.message_id)}>Show images</button>
        </p>
      )}
      {message.html !== null ? (
        <iframe title={`Message from ${message.from_name || message.from_addr}`} className={s.frame}
          sandbox="allow-popups allow-popups-to-escape-sandbox" referrerPolicy="no-referrer"
          srcDoc={bodyDocument(message.html, window.location.origin, imagesShown)} />
      ) : (
        <pre className={s.plain}>{message.text ?? ""}</pre>
      )}
    </div>
  );
}
