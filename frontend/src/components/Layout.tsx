import type { ReactNode } from "react";
import { Link } from "react-router-dom";

interface LayoutProps {
  children: ReactNode;
}

export function Layout({ children }: LayoutProps) {
  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="app-header-inner">
          <Link to="/" className="brand-link">
            Converge
          </Link>
          <p className="brand-tagline">
            Get the whole group there, even when winter doesn&apos;t cooperate.
          </p>
        </div>
      </header>
      <main className="app-main">{children}</main>
    </div>
  );
}
