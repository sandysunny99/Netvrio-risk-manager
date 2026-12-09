import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import AgentFlow from '../components/AgentFlow';
import type { AgentSpec, TraceEntry } from '../types/cases';

const spec = (name: string, title: string, depends_on: string[] = []): AgentSpec => ({
  name, title, responsibility: '', tools: [], depends_on, max_steps: 4, timeout_ms: 2000, output: 'findings', mode: 'deterministic',
});
const SPECS = [spec('a', 'Agent A'), spec('b', 'Agent B', ['a']), spec('feedback', 'Feedback')];
const trace = (agent: string, status: TraceEntry['status']): TraceEntry => ({
  agent, title: agent, status, started_at: 0, attempts: 1, depends_on: [], tool_calls: [], duration_ms: 1,
});

describe('AgentFlow', () => {
  it('shows "Not run" until a recorded trace says otherwise', () => {
    render(<AgentFlow specs={SPECS} />);
    expect(screen.getByRole('button', { name: 'Agent A: not run' })).toBeInTheDocument();
    expect(screen.queryByText(/Running/)).not.toBeInTheDocument();
  });

  it('takes each node state from the trace and hides the offline feedback agent', () => {
    render(<AgentFlow specs={SPECS} trace={[trace('a', 'completed'), trace('b', 'failed')]} />);
    expect(screen.getByRole('button', { name: 'Agent A: Completed' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Agent B: Failed' })).toBeInTheDocument();
    expect(screen.queryByText('Feedback')).not.toBeInTheDocument();
  });

  it('reports the clicked agent', () => {
    const onSelect = vi.fn();
    render(<AgentFlow specs={SPECS} onSelect={onSelect} />);
    fireEvent.click(screen.getByRole('button', { name: 'Agent B: not run' }));
    expect(onSelect).toHaveBeenCalledWith('b');
  });
});
