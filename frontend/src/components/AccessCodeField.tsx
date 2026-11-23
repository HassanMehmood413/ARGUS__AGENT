import { type FormEvent, useId, useState } from "react";

import { getAccessCode, setAccessCode } from "../api/client";

/**
 * The access code, entered once per browser session. Shown only when the
 * backend says it is required (live fixes or the public demo). The code is
 * never displayed back: only whether one is set.
 */
export function AccessCodeField() {
  const inputId = useId();
  const [saved, setSaved] = useState(() => getAccessCode() !== null);
  const [value, setValue] = useState("");

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const code = value.trim();
    if (!code) {
      return;
    }
    setAccessCode(code);
    setValue("");
    setSaved(true);
  }

  if (saved) {
    return (
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span>Access code set for this session.</span>
        <button
          type="button"
          onClick={() => {
            setAccessCode(null);
            setSaved(false);
          }}
          className="underline"
        >
          Forget it
        </button>
      </p>
    );
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-wrap items-end gap-2 text-sm">
      <div className="flex flex-col gap-1">
        <label htmlFor={inputId} className="font-semibold">
          Access code
        </label>
        <input
          id={inputId}
          type="password"
          autoComplete="off"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className="rounded border border-tomb-stone bg-night-sky p-2"
        />
      </div>
      <button type="submit" className="rounded border border-ghost-white px-3 py-2 font-semibold">
        Use for this session
      </button>
      <p className="w-full text-fog">
        Needed to approve fixes and to start investigations by hand.
      </p>
    </form>
  );
}
