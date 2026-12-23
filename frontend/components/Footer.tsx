/** Disclaimer shown on every page. */
export function Footer() {
  return (
    <footer className="mt-12 border-t border-line">
      <div className="mx-auto max-w-5xl px-4 py-6 text-center text-xs leading-relaxed text-muted">
        <p className="font-medium text-ink/80">
          For educational and research purposes only. No real-money betting. Predictions are probabilities, not
          guarantees.
        </p>
        <p className="mt-1">
          EdgeBoard is an independent project. Data via official APIs and public datasets.
        </p>
      </div>
    </footer>
  );
}
