export interface Debounced<T> {
  /** Calls `fn(value)` once `ms` have passed without another call; earlier values are dropped. */
  call: (value: T) => void;
  /** Makes the waiting call now, if there is one. */
  flush: () => void;
  /** Drops the waiting call. */
  cancel: () => void;
}

export function debounced<T>(fn: (value: T) => void, ms: number): Debounced<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let waiting: { value: T } | undefined;

  const cancel = () => {
    clearTimeout(timer);
    timer = undefined;
    waiting = undefined;
  };
  const flush = () => {
    const pending = waiting;
    cancel();
    if (pending) fn(pending.value);
  };
  const call = (value: T) => {
    clearTimeout(timer);
    waiting = { value };
    timer = setTimeout(flush, ms);
  };
  return { call, flush, cancel };
}
