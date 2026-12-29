import { Component, type ReactNode } from 'react'

const STALE = /dynamically imported module|Importing a module script failed|error loading dynamically/i

// Keeps a fault inside one view, so that the rest of the page goes on.
export class Guard extends Component<{ what: string; at?: string; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: unknown) {
    return { error: error instanceof Error ? error : new Error(String(error)) }
  }
  // Another tab or board starts afresh.
  componentDidUpdate(before: { at?: string }) {
    if (before.at !== this.props.at && this.state.error) this.setState({ error: null })
  }
  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return STALE.test(error.message)
      ? <div className="blank" role="alert"><p>This page is older than the server or cannot reach it</p><button type="button" onClick={() => location.reload()}>Reload the page</button></div>
      : <div className="blank" role="alert"><p>{this.props.what} stopped working</p><p className="problem">{error.message}</p><button type="button" onClick={() => this.setState({ error: null })}>Try again</button></div>
  }
}
