import { Component, type ReactNode } from "react";
import { Button, Empty } from "./ui";

/** Keeps a failure in one view from taking the navigation and the other views with it. */
export class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <Empty title="This view stopped working">
        <Button onClick={() => this.setState({ failed: false })}>Reload the view</Button>
      </Empty>
    );
  }
}
