import React from 'react';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/button';

/**
 * Shared page shell for full-height dashboard pages that show a loading
 * spinner, a back-to-dashboard header, and a title/description.
 */
export default function PageShell({ loading, title, description, actions, children }) {
  const navigate = useNavigate();

  if (loading) {
    return (
      <div className="h-full bg-slate-950 flex justify-center items-center">
        <Loader2 className="h-8 w-8 text-teal-400 animate-spin" />
      </div>
    );
  }

  return (
    <div className="h-full bg-slate-950 p-2 text-slate-200 flex flex-col overflow-hidden">
      <div className="shrink-0 flex flex-col md:flex-row md:items-center justify-between gap-4 mb-4">
        <div>
          <Button
            variant="ghost"
            onClick={() => navigate('/dashboard')}
            className="pl-0 hover:pl-1 transition-all text-slate-400 hover:text-white hover:bg-transparent mb-2"
          >
            <ArrowLeft className="h-4 w-4 mr-2" />
            Back to Dashboard
          </Button>
          <h1 className="text-2xl font-bold text-white tracking-tight">{title}</h1>
          <p className="text-slate-400 text-sm mt-1">{description}</p>
        </div>
        {actions}
      </div>
      {children}
    </div>
  );
}
