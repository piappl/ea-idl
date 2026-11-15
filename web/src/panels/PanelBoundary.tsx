import { Component, type ReactNode } from "react";
import { errorMessage } from "../api/client";

/** Shows a pane's render error in the pane, instead of the whole app going blank. */
export class PanelBoundary extends Component<{ children: ReactNode }, { error: unknown }> {
  state: { error: unknown } = { error: null };

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  render() {
    if (this.state.error !== null) {
      return <div className="panel error">{errorMessage(this.state.error)}</div>;
    }
    return this.props.children;
  }
}
