import clsx from "clsx";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps } from "recharts";

import { Button, Card } from "@/components/ui";
import type { CountBucket } from "@/types/api";
import { downloadCsv, formatNumber } from "@/utils/format";

// Single-series charts: slot 1 of the validated categorical palette; text stays in ink tokens.
const SERIES = "var(--color-series-1)";
const GRID = "var(--color-chart-grid)";
const AXIS_TEXT = { fill: "#52514e", fontSize: 12 };

interface Props {
  title: string;
  data: CountBucket[];
  /** "horizontal" bars suit long category names; "vertical" columns suit time. */
  orientation?: "horizontal" | "vertical";
  valueLabel?: string;
  exportName: string;
}

function ChartTooltip({ active, payload, valueLabel }: TooltipContentProps & { valueLabel: string }) {
  if (!active || !payload?.length) return null;
  const item = payload[0]!.payload as CountBucket;
  return (
    <div className="rounded-lg bg-white px-3 py-2 text-sm shadow-lg ring-1 ring-slate-200">
      <p className="font-medium text-slate-900">{item.label}</p>
      <p className="text-slate-600">
        {valueLabel}: <span className="font-semibold text-slate-900">{formatNumber(item.count)}</span>
      </p>
    </div>
  );
}

export function BarChartCard({ title, data, orientation = "horizontal", valueLabel = "Employees", exportName }: Props) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const horizontal = orientation === "horizontal";
  const height = horizontal ? Math.max(180, data.length * 36 + 40) : 260;

  return (
    <Card
      title={title}
      actions={
        <>
          <div className="flex rounded-lg ring-1 ring-slate-200" role="group" aria-label={`${title} view`}>
            {(["chart", "table"] as const).map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={view === v}
                onClick={() => setView(v)}
                className={clsx(
                  "px-2.5 py-1 text-xs font-medium capitalize first:rounded-l-lg last:rounded-r-lg",
                  view === v ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-50",
                )}
              >
                {v}
              </button>
            ))}
          </div>
          <Button
            variant="ghost"
            className="px-2 py-1 text-xs"
            onClick={() => downloadCsv(`${exportName}.csv`, [["Category", valueLabel], ...data.map((d) => [d.label, d.count])])}
          >
            Export CSV
          </Button>
        </>
      }
    >
      {data.length === 0 ? (
        <p className="py-10 text-center text-sm text-slate-500">No data yet</p>
      ) : view === "table" ? (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-left text-xs text-slate-500 uppercase">
              <th scope="col" className="py-2 font-semibold">Category</th>
              <th scope="col" className="py-2 text-right font-semibold">{valueLabel}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.map((d) => (
              <tr key={d.label}>
                <td className="py-2 text-slate-700">{d.label}</td>
                <td className="py-2 text-right font-medium text-slate-900 tabular-nums">{formatNumber(d.count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div style={{ height }} role="img" aria-label={`${title}: ${data.map((d) => `${d.label} ${d.count}`).join(", ")}`}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={data}
              layout={horizontal ? "vertical" : "horizontal"}
              margin={{ top: 4, right: 16, bottom: 0, left: horizontal ? 8 : 0 }}
              barCategoryGap={horizontal ? 8 : 4}
            >
              <CartesianGrid stroke={GRID} horizontal={!horizontal} vertical={horizontal} />
              {horizontal ? (
                <>
                  <XAxis type="number" tick={AXIS_TEXT} axisLine={false} tickLine={false} allowDecimals={false} />
                  <YAxis type="category" dataKey="label" width={130} tick={AXIS_TEXT} axisLine={false} tickLine={false} />
                </>
              ) : (
                <>
                  <XAxis dataKey="label" tick={AXIS_TEXT} axisLine={false} tickLine={false} interval="preserveStartEnd" />
                  <YAxis tick={AXIS_TEXT} axisLine={false} tickLine={false} allowDecimals={false} width={40} />
                </>
              )}
              <Tooltip cursor={{ fill: "rgba(15, 23, 42, 0.04)" }} content={(props) => <ChartTooltip {...props} valueLabel={valueLabel} />} />
              <Bar dataKey="count" fill={SERIES} maxBarSize={24} radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </Card>
  );
}
