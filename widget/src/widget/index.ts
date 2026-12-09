import "./widget.css";
import { Widget } from "./Widget";

const boot = (): void => {
  new Widget().mount();
};

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot, { once: true });
} else {
  boot();
}
