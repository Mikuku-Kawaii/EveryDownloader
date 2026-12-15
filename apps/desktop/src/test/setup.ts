import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

Object.defineProperty(window, 'matchMedia', {
  configurable: true,
  value: (media: string) => Object.assign(new EventTarget(), {
    media, matches: false, onchange: null, addListener() {}, removeListener() {},
  }),
});

class TestResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
window.ResizeObserver = TestResizeObserver;

const dialog = HTMLDialogElement.prototype;
dialog.showModal = function () { this.open = true; };
dialog.close = function () {
  if (!this.open) return;
  this.open = false;
  this.dispatchEvent(new Event('close'));
};

const element = HTMLElement.prototype;
element.showPopover = function () {
  this.setAttribute('data-open', '');
  this.style.display = 'grid';
};
element.hidePopover = function () {
  this.removeAttribute('data-open');
  this.style.display = 'none';
};
element.togglePopover = function () {
  if (this.hasAttribute('data-open')) this.hidePopover();
  else this.showPopover();
  return this.hasAttribute('data-open');
};
