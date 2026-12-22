// Browsers only offer the clipboard API over HTTPS, and this page is often opened as http://<pi>:8080.
export async function copy(input) {
  try { await navigator.clipboard.writeText(input.value); return "Copied."; } catch { /* fall through */ }
  input.focus(); input.select();
  return document.execCommand("copy") ? "Copied." : "Selected. Press Ctrl+C or Cmd+C to copy.";
}
