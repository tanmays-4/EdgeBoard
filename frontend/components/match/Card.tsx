/** Rounded surface used by every tab section, with an optional heading. */
export function Card({ title, children, className = "" }: { title?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`overflow-hidden rounded-2xl border border-line bg-surface ${className}`}>
      {title && <h3 className="border-b border-line px-4 py-2.5 text-[13px] font-bold">{title}</h3>}
      {children}
    </section>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-4 py-8 text-center text-[13px] text-muted">{children}</p>;
}

export function TabSkeleton() {
  return (
    <div className="space-y-3" aria-busy="true">
      {[0, 1].map((i) => (
        <div key={i} className="h-40 animate-pulse rounded-2xl border border-line bg-surface" />
      ))}
    </div>
  );
}
