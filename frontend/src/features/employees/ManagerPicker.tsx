import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useId, useState, type KeyboardEvent } from "react";

import { employeesApi } from "@/api/endpoints";
import { Input } from "@/components/ui";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { EmployeeListItem, EmployeeRef } from "@/types/api";

interface Props {
  id: string;
  value: EmployeeRef | null;
  excludeId?: string;
  onChange: (value: EmployeeRef | null) => void;
  invalid?: boolean;
}

/** Server-side search instead of a giant <select>: organisations can have thousands of employees. */
export function ManagerPicker({ id, value, excludeId, onChange, invalid }: Props) {
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const q = useDebouncedValue(term.trim(), 250);
  const listId = useId();
  const { data, isFetching } = useQuery({
    queryKey: ["employees", "manager-search", q],
    queryFn: ({ signal }) => employeesApi.list({ q, page_size: 8, sort: "name" }, signal),
    enabled: open && q.length >= 2,
  });
  const options = (data?.items ?? []).filter((e) => e.id !== excludeId);
  const showList = open && q.length >= 2;

  const choose = (e: EmployeeListItem) => {
    onChange({ id: e.id, employee_code: e.employee_code, full_name: e.full_name });
    setTerm("");
    setOpen(false);
  };

  const onKeyDown = (ev: KeyboardEvent<HTMLInputElement>) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      setOpen(true);
      if (options.length) setActive((i) => (i + (ev.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if (ev.key === "Enter" && showList && options[active]) {
      ev.preventDefault();
      choose(options[active]);
    } else if (ev.key === "Escape") {
      setOpen(false);
    }
  };

  if (value) {
    return (
      <div className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 text-sm ring-1 ring-slate-200">
        <span>
          {value.full_name} <span className="font-mono text-xs text-slate-500">{value.employee_code}</span>
        </span>
        <button type="button" className="text-sm font-medium text-brand-700 hover:text-brand-800" onClick={() => onChange(null)}>
          Change
        </button>
      </div>
    );
  }

  return (
    <div className="relative">
      <Input
        id={id}
        role="combobox"
        aria-expanded={showList && options.length > 0}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && options[active] ? `${listId}-${active}` : undefined}
        aria-invalid={invalid}
        placeholder="Type at least 2 letters to search"
        autoComplete="off"
        value={term}
        onChange={(e) => {
          setTerm(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={onKeyDown}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
      />
      {showList && (
        <ul id={listId} role="listbox" className="absolute z-20 mt-1 max-h-64 w-full overflow-auto rounded-lg bg-white py-1 shadow-lg ring-1 ring-slate-200">
          {isFetching && !options.length && <li className="px-3 py-2 text-sm text-slate-500">Searching…</li>}
          {!isFetching && !options.length && <li className="px-3 py-2 text-sm text-slate-500">No matches</li>}
          {options.map((e, i) => (
            <li
              key={e.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              // mousedown (not click) so the choice lands before the input's blur closes the list.
              onMouseDown={(ev) => {
                ev.preventDefault();
                choose(e);
              }}
              onMouseEnter={() => setActive(i)}
              className={clsx("cursor-pointer px-3 py-2 text-sm", i === active && "bg-slate-100")}
            >
              <span className="font-medium text-slate-900">{e.full_name}</span>{" "}
              <span className="text-xs text-slate-500">
                {e.employee_code} · {e.designation?.name ?? "—"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
