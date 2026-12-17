interface ErrorBannerProps {
  message: string | null;
  details?: string[];
}

export function ErrorBanner({ message, details }: ErrorBannerProps) {
  if (!message) {
    return null;
  }

  return (
    <div className="error-banner" role="alert">
      <div>{message}</div>
      {details && details.length > 0 ? (
        <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
          {details.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
