function ErrorBanner({ startupError, bannerError }) {
  if (!startupError && !bannerError) {
    return null;
  }

  return <div className="error-banner">{startupError || bannerError}</div>;
}

export default ErrorBanner;
