import React from "react";

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, message: String(error?.message || "Render error") };
  }

  componentDidCatch(error, info) {
    // noop
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: "20px", color: "var(--bright)", fontFamily: "var(--font-mono)" }}>
          <div style={{ color: "var(--amber)", marginBottom: "8px" }}>[UI ERROR]</div>
          <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "16px" }}>{this.state.message}</div>
          <div style={{ fontSize: "12px", color: "var(--dim)" }}>
            Check LOGS domain for details. Navigate using the left icon rail.
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

export default ErrorBoundary;
