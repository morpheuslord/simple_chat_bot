import { Loader } from "./Loader";

// Entry point: runs once the script is executed and leaves no globals behind.
const script =
  document.currentScript instanceof HTMLScriptElement
    ? document.currentScript
    : document.querySelector<HTMLScriptElement>('script[data-bot][src*="loader.js"]');

const start = (): void => {
  Loader.fromScript(script)?.start();
};

if (document.body) {
  start();
} else {
  document.addEventListener("DOMContentLoaded", start, { once: true });
}
