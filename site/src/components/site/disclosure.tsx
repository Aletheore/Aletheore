export function Disclosure({ summary, children }: { summary: string; children: React.ReactNode }) {
  return (
    <details className="more">
      <summary>{summary}</summary>
      {children}
    </details>
  );
}
