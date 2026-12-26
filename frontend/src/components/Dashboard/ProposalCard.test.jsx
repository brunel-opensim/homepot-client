import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import ProposalCard from './ProposalCard';

describe('ProposalCard', () => {
  it('shows a muted label when no proposal exists', () => {
    render(<ProposalCard proposal={null} />);

    expect(screen.getByText('No AI Proposal')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('notifies the caller when reviewing an existing proposal', () => {
    const onReview = vi.fn();
    render(<ProposalCard proposal={{ plan_id: 'plan-42' }} onReview={onReview} />);

    fireEvent.click(screen.getByRole('button', { name: /Review AI Proposal/i }));
    expect(onReview).toHaveBeenCalledWith('plan-42');
  });

  it('navigates to the proposal page when no callback is given', () => {
    const assign = vi.fn();
    const locationSpy = vi.spyOn(window, 'location', 'get').mockReturnValue({
      ...window.location,
      assign,
    });

    const { unmount } = render(<ProposalCard proposal={{ plan_id: 'plan-42' }} />);
    fireEvent.click(screen.getByRole('button', { name: /Review AI Proposal/i }));
    expect(assign).toHaveBeenCalledWith('/ai-proposals?plan=plan-42');
    unmount();

    render(<ProposalCard proposal={{}} />);
    fireEvent.click(screen.getByRole('button', { name: /Review AI Proposal/i }));
    expect(assign).toHaveBeenCalledWith('/ai-proposals');
    locationSpy.mockRestore();
  });
});
