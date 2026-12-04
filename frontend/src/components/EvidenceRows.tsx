import type { EvidenceItem } from '../types';
import { formatDate } from '../utils';

const classificationStyles: Record<string, string> = {
  observed: 'bg-sky-50 text-sky-800',
  inferred: 'bg-amber-50 text-amber-800',
  masked: 'bg-slate-100 text-slate-600',
  not_recorded: 'bg-slate-100 text-slate-500',
  verified: 'bg-emerald-50 text-emerald-800',
};

export default function EvidenceRows({
  items,
  emptyLabel = 'No relevant evidence recorded.',
}: {
  items: EvidenceItem[];
  emptyLabel?: string;
}) {
  if (items.length === 0) {
    return <p className="text-xs text-slate-500">{emptyLabel}</p>;
  }

  return (
    <dl className="divide-y divide-slate-100">
      {items.map((item, index) => (
        <div key={`${item.label}-${index}`} className="grid gap-1 py-2 sm:grid-cols-[minmax(9rem,0.75fr)_minmax(0,1.5fr)] sm:gap-3">
          <dt className="text-xs font-medium text-slate-500">{item.label}</dt>
          <dd className="min-w-0 break-words text-xs text-slate-800">
            <span>{String(item.value)}</span>
            <span className={`ml-2 inline-flex rounded-full px-1.5 py-0.5 align-middle text-[9px] font-semibold uppercase ${classificationStyles[item.classification] || classificationStyles.observed}`}>
              {item.classification.replaceAll('_', ' ')}
            </span>
            {item.timestamp && (
              <span className="mt-1 block text-[10px] text-slate-400">
                {formatDate(item.timestamp)} · {item.source}
              </span>
            )}
            {!item.timestamp && <span className="ml-1 text-[10px] text-slate-400">· {item.source}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}
