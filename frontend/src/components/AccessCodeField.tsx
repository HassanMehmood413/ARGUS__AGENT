import { type FormEvent, useId, useState } from "react";

import { getAccessCode, setAccessCode } from "../api/client";
import { BUTTON_QUIET } from "./dashboard/ui";

interface AccessCodeFieldProps {
  /** Told whether a code is set, after it is saved or forgotten. */
  onChange?: (saved: boolean) => void;
}

/**
 * The access code, entered once per browser session. Shown only when the
 * backend says it is required (live fixes or the public demo). The code is
 * never displayed back: only whether one is set.
 */
export function AccessCodeField({ onChange }: AccessCodeFieldProps) {
  const inputId = useId();
  const hintId = useId();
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
    onChange?.(true);
  }

  if (saved) {
    return (
      <p className="flex flex-wrap items-center gap-3 text-sm">
        <span>Access code set for this session.</span>
        <button
          type="button"
          onClick={() => {
            setAccessCode(null);
            setSaved(false);
            onChange?.(false);
          }}
          className={BUTTON_QUIET}
        >
          Forget it
        </button>
      </p>
    );
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-2 text-sm">
      <label htmlFor={inputId} className="font-medium">
        Access code
      </label>
      <div className="flex flex-wrap gap-2">
        <input
          id={inputId}
          type="password"
          autoComplete="off"
          aria-describedby={hintId}
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className="min-h-11 min-w-0 flex-1 rounded-full border border-border bg-background px-4 text-base text-foreground"
        />
        <button type="submit" className={BUTTON_QUIET}>
          Use for this session
        </button>
      </div>
      <p id={hintId} className="text-muted-foreground">
        Needed to approve fixes and to start investigations by hand.
      </p>
    </form>
  );
}
