import { Check, ChevronDown } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

export interface SelectOption {
  value: string;
  label: string;
  badge?: string;
  tone?: string;
  disabled?: boolean;
}

export interface SelectProps {
  options: SelectOption[];
  value: string;
  onChange: (value: string) => void;
  ariaLabel: string;
  description?: string;
  id?: string;
  size?: 'sm' | 'md';
  disabled?: boolean;
  placeholder?: string;
  className?: string;
  triggerPrefix?: ReactNode;
  align?: 'start' | 'end';
  compactLabel?: boolean;
}

/** 缺少锚点定位时，按触发器两侧的可用空间放置菜单。 */
function placeMenu(button: HTMLElement, menu: HTMLElement, align: 'start' | 'end') {
  if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('position-area: block-end')) return;
  const position = () => {
    const r = button.getBoundingClientRect();
    menu.style.minWidth = r.width + 'px';
    const left = align === 'end' ? r.right - menu.offsetWidth : r.left;
    const top = r.bottom + 5 + menu.offsetHeight <= window.innerHeight - 8 ? r.bottom + 5 : r.top - menu.offsetHeight - 5;
    menu.style.left = Math.max(8, Math.min(left, window.innerWidth - menu.offsetWidth - 8)) + 'px';
    menu.style.top = Math.max(8, top) + 'px';
  };
  position();
  window.addEventListener('resize', position);
  window.addEventListener('scroll', position, true);
  return () => {
    window.removeEventListener('resize', position);
    window.removeEventListener('scroll', position, true);
  };
}

/** 焦点留在触发器，方向键仅移动高亮，确认时才提交受控值。 */
export function Select({
  options, value, onChange, ariaLabel, id, size = 'md', disabled, placeholder = '请选择',
  className = '', triggerPrefix, align = 'start', compactLabel, description,
}: SelectProps) {
  const uid = useId().replace(/:/g, '');
  const listId = 'ed-options-' + uid;
  const anchor = '--ed-select-' + uid;
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const typeBuffer = useRef('');
  const typeTimer = useRef<number | undefined>(undefined);
  const [highlight, setHighlight] = useState<string | null>(null);
  const selected = options.find((option) => option.value === value);
  const enabled = options.filter((option) => !option.disabled);
  const unavailable = disabled || !enabled.length;
  const open = !unavailable && highlight !== null;
  const current = enabled.find((option) => option.value === (highlight ?? value)) ?? enabled[0];
  const activeId = open ? listId + '-' + options.indexOf(current) : undefined;

  useEffect(() => () => { window.clearTimeout(typeTimer.current); }, []);

  useLayoutEffect(() => {
    if (!open) {
      setHighlight(null);
      return;
    }
    const list = menu.current!;
    list.showPopover?.();
    const cleanup = placeMenu(trigger.current!, list, align);
    return () => {
      cleanup?.();
      list.hidePopover?.();
    };
  }, [open, align]);

  useLayoutEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView?.({ block: 'nearest' });
  }, [activeId]);

  function choose(option: SelectOption) {
    setHighlight(null);
    trigger.current?.focus();
    if (value !== option.value) onChange(option.value);
  }

  function handleKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (unavailable || event.nativeEvent.isComposing || event.ctrlKey || event.metaKey) return;
    const index = enabled.findIndex((option) => option.value === (highlight ?? value));
    const count = enabled.length;
    switch (event.key) {
      case 'ArrowDown':
        setHighlight(enabled[(index + 1) % count].value);
        break;
      case 'ArrowUp':
        setHighlight(enabled[index <= 0 ? count - 1 : index - 1].value);
        break;
      case 'Home':
      case 'End':
        setHighlight(enabled[event.key === 'Home' ? 0 : count - 1].value);
        break;
      case 'Enter':
      case ' ':
        if (open) choose(current);
        else setHighlight(current.value);
        break;
      case 'Escape':
        if (!open) return;
        event.stopPropagation();
        setHighlight(null);
        break;
      default: {
        if (event.altKey || event.key.length !== 1 || event.key === ' ') return;
        const nextBuffer = (typeBuffer.current + event.key).toLocaleLowerCase();
        typeBuffer.current = nextBuffer;
        window.clearTimeout(typeTimer.current);
        typeTimer.current = window.setTimeout(() => { typeBuffer.current = ''; }, 550);
        const start = index >= 0 ? (index + 1) % count : 0;
        const rotated = [...enabled.slice(start), ...enabled.slice(0, start)];
        const match =
          rotated.find((option) => option.label.toLocaleLowerCase().startsWith(nextBuffer)) ??
          (nextBuffer.length > 1
            ? enabled.find((option) => option.label.toLocaleLowerCase().startsWith(event.key.toLocaleLowerCase()))
            : undefined);
        if (!match) return;
        if (open) setHighlight(match.value);
        else if (value !== match.value) onChange(match.value);
        break;
      }
    }
    event.preventDefault();
  }

  return (
    <div className={('ed-select ' + className).trim()} data-size={size}>
      <button
        type="button" role="combobox" id={id ?? 'ed-trigger-' + uid} ref={trigger}
        className="ed-select-trigger" style={{ anchorName: anchor }} popoverTarget={listId}
        aria-label={ariaLabel} aria-expanded={open} aria-controls={listId} aria-activedescendant={activeId}
        disabled={unavailable} title={description || selected?.label || placeholder} aria-description={description}
        onKeyDown={handleKey} onBlur={() => setHighlight(null)}
        onClick={(event) => {
          event.preventDefault();
          setHighlight(open ? null : current.value);
        }}
      >
        {triggerPrefix}
        {selected?.tone && <span className="ed-select-dot" data-tone={selected.tone} aria-hidden />}
        <span className="ed-select-label">{selected?.label ?? placeholder}</span>
        {!compactLabel && selected?.badge && <span className="ed-select-badge">{selected.badge}</span>}
        <ChevronDown className="ed-select-chevron" size={14} aria-hidden />
      </button>
      <div
        ref={menu} id={listId} role="listbox" aria-labelledby={id ?? 'ed-trigger-' + uid}
        className="ed-select-menu" data-align={align} style={{ positionAnchor: anchor }}
        popover="auto" hidden={!open}
        onBeforeToggle={(event) => { if (event.newState === 'closed') setHighlight(null); }}
        onMouseDown={(event) => event.preventDefault()}
      >
        {open && options.map((option, index) => (
          <button
            type="button" key={option.value} id={listId + '-' + index} role="option" tabIndex={-1}
            disabled={option.disabled} aria-selected={option.value === value} data-highlighted={option === current}
            onClick={() => choose(option)}
          >
            {option.tone && <span className="ed-select-dot" data-tone={option.tone} aria-hidden />}
            <span className="ed-select-label">{option.label}</span>
            {option.badge && <span className="ed-select-badge">{option.badge}</span>}
            {option.value === value && <Check size={14} aria-hidden />}
          </button>
        ))}
      </div>
    </div>
  );
}
