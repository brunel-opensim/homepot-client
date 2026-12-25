import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Loader2,
  Sparkles,
  Square,
  SquarePen,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useAIConversation } from '@/hooks/useAIConversation';
import ProposalCard from './ProposalCard';
import './AskAIWidget.css';

function CopyButton({ text, label = 'Copy response' }) {
  const [status, setStatus] = useState('');
  const timeoutRef = useRef(null);
  useEffect(() => () => clearTimeout(timeoutRef.current), []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setStatus('Copied');
    } catch {
      setStatus('Copy unavailable');
    }
    clearTimeout(timeoutRef.current);
    timeoutRef.current = setTimeout(() => setStatus(''), 2000);
  };
  return (
    <button type="button" className="ai-text-action" onClick={copy} aria-label={label}>
      {status === 'Copied' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      <span role="status">{status || 'Copy'}</span>
    </button>
  );
}

const markdownComponents = {
  pre({ children }) {
    const text = React.Children.toArray(children)
      .map((child) => child.props?.children || '')
      .join('');
    return (
      <div className="ai-code-block">
        <CopyButton text={text.replace(/\n$/, '')} label="Copy code" />
        <pre>{children}</pre>
      </div>
    );
  },
  table({ children }) {
    return (
      <div className="ai-table-scroll">
        <table>{children}</table>
      </div>
    );
  },
};

function MessageDetails({ message }) {
  const trust = message.trust;
  const sources = message.sources || [];
  const activity = message.activity || [];
  if (!trust && !sources.length && !activity.length) return null;
  return (
    <details className="ai-details">
      <summary>Details</summary>
      <div className="ai-details-body">
        {sources.length > 0 && (
          <div>
            <p>Evidence</p>
            <ul>
              {sources.map((source) => (
                <li key={source}>
                  <code>{source}</code>
                </li>
              ))}
            </ul>
          </div>
        )}
        {trust && trust.trust_mode !== 'informational' && (
          <div>
            <p className="ai-validation-label">{trust.trust_mode_label}</p>
            {trust.trust_score != null && (
              <p>Validation trust: {Math.round(trust.trust_score * 100)}%</p>
            )}
            {(trust.gates || []).map((gate, index) => (
              <p key={`${gate.gate_id}-${index}`}>
                Gate {gate.gate_id} ({gate.name}):{' '}
                <span className={gate.status === 'pass' ? 'ai-gate-pass' : 'ai-gate-fail'}>
                  {gate.status}
                </span>
                . {(gate.checks || []).map((check) => check.message).join(' ') || gate.error}
              </p>
            ))}
            {!trust.actionable && <p>Advisory only. Device actions require separate review.</p>}
          </div>
        )}
        {activity.length > 0 && (
          <ul>
            {activity.map((event, index) => (
              <li key={event.id || index}>{event.type}</li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}

function ConversationMessage({ message }) {
  const assistant = message.role === 'assistant';
  const resolved =
    message.routing?.resolved ||
    (message.trust?.trust_mode === 'informational' ? 'knowledge' : null);
  const resolvedLabel = resolved === 'fleet_summary' ? 'Fleet summary' : resolved;
  return (
    <article
      className={`ai-turn ${assistant ? 'ai-assistant-turn' : 'ai-user-turn'}`}
      aria-label={assistant ? 'HOMEPOT AI response' : 'Your message'}
    >
      <div className="ai-speaker">{assistant ? 'HOMEPOT AI' : 'You'}</div>
      <div className="ai-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
          {message.content}
        </ReactMarkdown>
      </div>
      {assistant && (
        <>
          <div className="ai-message-meta">
            {resolvedLabel && (
              <span className={resolved === 'fleet_summary' ? '' : 'capitalize'}>
                {resolvedLabel}
              </span>
            )}
            {message.provider && (
              <span>
                {message.provider}
                {message.model ? ` / ${message.model}` : ''}
              </span>
            )}
            {message.elapsedMs != null && <span>{Math.round(message.elapsedMs / 1000)} s</span>}
          </div>
          <CopyButton text={message.content} />
          {message.toolCalls?.length > 0 && (
            <ul className="ai-activity ai-activity-done" aria-label="AI actions taken">
              {message.toolCalls.map((tc) => (
                <li key={tc.key} className="ai-activity-step">
                  <Check className="ai-activity-check" aria-hidden="true" />
                  <span>{tc.label}</span>
                </li>
              ))}
            </ul>
          )}
          <MessageDetails message={message} />
          <ProposalCard proposal={message.proposal} />
        </>
      )}
    </article>
  );
}

function providerStatusText(provider) {
  if (provider.healthy === false) return 'Provider unavailable';
  if (provider.healthy === true) return 'Connected';
  return 'Status unknown';
}

function ProviderStatus({ provider }) {
  if (!provider) return null;
  return (
    <span
      className={`ai-provider-status ${provider.healthy === false ? 'is-unhealthy' : ''}`}
      title={`${provider.current}${provider.model ? ` / ${provider.model}` : ''}`}
    >
      {providerStatusText(provider)}
    </span>
  );
}

function EmptyConversation({ prompts, onSelect }) {
  return (
    <div className="ai-empty-state">
      <Sparkles aria-hidden="true" />
      <p>Ask about system status, anomalies, or how to perform a task.</p>
      <div className="ai-suggestions">
        {prompts.map((prompt) => (
          <button type="button" key={prompt} onClick={() => onSelect(prompt)}>
            {prompt}
          </button>
        ))}
      </div>
    </div>
  );
}

function ActiveRun({ query, loadingMessage, activity, streamText, slowHint }) {
  return (
    <div className="ai-active-run">
      <div className="ai-user-turn">
        <div className="ai-speaker">You</div>
        <p>{query}</p>
      </div>
      <div className="ai-progress" role="status">
        <Loader2 className="animate-spin" aria-hidden="true" />
        <span>{loadingMessage}</span>
      </div>
      {activity.length > 0 && (
        <ul className="ai-activity" aria-label="AI activity">
          {activity.map((step, index) => {
            const isLast = index === activity.length - 1;
            return (
              <li key={step.key} className="ai-activity-step">
                {isLast ? (
                  <Loader2 className="ai-activity-spinner animate-spin" aria-hidden="true" />
                ) : (
                  <Check className="ai-activity-check" aria-hidden="true" />
                )}
                <span>{step.label}</span>
              </li>
            );
          })}
        </ul>
      )}
      {streamText && (
        <div className="ai-markdown ai-streaming">
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
            {streamText}
          </ReactMarkdown>
        </div>
      )}
      {slowHint && (
        <p className="ai-inline-note">Still working. You can stop this response at any time.</p>
      )}
    </div>
  );
}

function ErrorNotice({ error }) {
  return (
    <div className="ai-inline-error" role="alert">
      <p>The assistant couldn&apos;t answer that</p>
      <p>{error}</p>
    </div>
  );
}

function CancelledNotice({ cancelConfirmed }) {
  return (
    <div className="ai-inline-note" role="status">
      <p>Query cancelled</p>
      <p>
        {cancelConfirmed
          ? 'Nothing was saved. The abandoned answer is discarded rather than stored in memory.'
          : 'Stopped on this page. The answer may have finished server-side before the cancel arrived.'}
      </p>
    </div>
  );
}

function usePromptHistory(messages, query, setQuery, loading) {
  const [historyCursor, setHistoryCursor] = useState(null);
  const [historyDraft, setHistoryDraft] = useState('');
  const promptHistory = messages
    .filter((message) => message.role === 'user')
    .map((message) => message.content);

  useEffect(() => {
    setHistoryCursor(null);
    setHistoryDraft('');
  }, [messages.length]);

  const recallPreviousPrompt = () => {
    if (loading || promptHistory.length === 0) return;
    if (historyCursor === null) {
      setHistoryDraft(query);
      const next = promptHistory.length - 1;
      setHistoryCursor(next);
      setQuery(promptHistory[next]);
      return;
    }
    if (historyCursor > 0) {
      const next = historyCursor - 1;
      setHistoryCursor(next);
      setQuery(promptHistory[next]);
    }
  };

  const recallNextPrompt = () => {
    if (historyCursor === null) return;
    if (historyCursor < promptHistory.length - 1) {
      const next = historyCursor + 1;
      setHistoryCursor(next);
      setQuery(promptHistory[next]);
      return;
    }
    setHistoryCursor(null);
    setQuery(historyDraft);
  };

  const setQueryFromInput = (value) => {
    if (historyCursor !== null) setHistoryCursor(null);
    setQuery(value);
  };

  return {
    promptHistory,
    historyCursor,
    recallPreviousPrompt,
    recallNextPrompt,
    setQueryFromInput,
  };
}

function handlePromptHistoryKey(event, history, context) {
  if (event.key === 'ArrowUp' && !context.loading && history.promptHistory.length > 0) {
    const input = context.inputRef.current;
    const atStart = !input || (input.selectionStart === 0 && input.selectionEnd === 0);
    if (!context.query || atStart) {
      event.preventDefault();
      history.recallPreviousPrompt();
      return true;
    }
  }
  if (event.key === 'ArrowDown' && history.historyCursor !== null) {
    event.preventDefault();
    history.recallNextPrompt();
    return true;
  }
  return false;
}

function isSubmitKey(event) {
  return (
    event.key === 'Enter' &&
    !event.shiftKey &&
    !event.nativeEvent.isComposing &&
    event.keyCode !== 229
  );
}

function ProviderSelect({ c }) {
  if (!c.llmProvider) return null;
  if (!c.isAdmin) {
    return (
      <span className="ai-provider-readonly" title="LLM provider (read-only)">
        {c.llmProvider.current || 'ollama'}
      </span>
    );
  }
  const hasKey = (name) => c.llmProvider.available?.find((p) => p.name === name)?.has_api_key;
  return (
    <select
      aria-label="Switch LLM provider"
      title="Switch LLM provider (admin only)"
      value={c.llmProvider.current || 'ollama'}
      onChange={(e) => c.handleSwitchProvider(e.target.value)}
      disabled={c.loading || c.llmSwitching}
    >
      <option value="ollama">Ollama</option>
      <option value="openai">OpenAI{hasKey('openai') ? '' : ' (no key)'}</option>
      <option value="anthropic">Anthropic{hasKey('anthropic') ? '' : ' (no key)'}</option>
    </select>
  );
}

function Composer({ c, inputRef }) {
  const history = usePromptHistory(c.messages, c.query, c.setQuery, c.loading);

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    input.style.height = 'auto';
    input.style.height = `${Math.min(96, Math.max(42, input.scrollHeight))}px`;
  }, [c.query, inputRef]);

  const handleKeyDown = (event) => {
    if (handlePromptHistoryKey(event, history, { loading: c.loading, query: c.query, inputRef })) {
      return;
    }
    if (isSubmitKey(event)) {
      event.preventDefault();
      if (c.query.trim() && !c.loading) c.handleAsk(event);
    }
  };

  return (
    <form className="ai-composer" onSubmit={c.handleAsk}>
      <textarea
        ref={inputRef}
        aria-label="Message HOMEPOT AI"
        spellCheck="true"
        lang="en"
        value={c.query}
        onChange={(e) => history.setQueryFromInput(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="Ask a question or continue…"
        rows={2}
        disabled={c.loading}
      />
      <div className="ai-composer-controls">
        <select
          aria-label="AI query mode"
          value={c.mode}
          onChange={(e) => c.setMode(e.target.value)}
          disabled={c.loading}
        >
          {c.aiModes.map((mode) => (
            <option key={mode.id} value={mode.id}>
              {mode.label}
            </option>
          ))}
        </select>
        <ProviderSelect c={c} />
        {c.llmSwitching && (
          <Loader2 className="ai-switching animate-spin" aria-label="Switching provider" />
        )}
        <button
          type="button"
          onClick={history.recallPreviousPrompt}
          disabled={
            c.loading ||
            history.promptHistory.length === 0 ||
            (history.historyCursor !== null && history.historyCursor === 0)
          }
          className="ai-icon-action"
          aria-label="Previous prompt"
          title="Previous prompt (Up arrow)"
        >
          <ChevronUp aria-hidden="true" />
        </button>
        <button
          type="button"
          onClick={history.recallNextPrompt}
          disabled={history.historyCursor === null}
          className="ai-icon-action"
          aria-label="Next prompt"
          title="Next prompt (Down arrow)"
        >
          <ChevronDown aria-hidden="true" />
        </button>
        <button
          type={c.loading ? 'button' : 'submit'}
          onClick={c.loading ? c.handleCancel : undefined}
          className="ai-send"
          disabled={!c.loading && (!c.query.trim() || c.llmSwitching)}
          aria-label={c.loading ? 'Stop' : 'Send'}
          title={c.loading ? 'Stop (Esc)' : 'Send'}
        >
          {c.loading ? <Square aria-hidden="true" /> : <ArrowUp aria-hidden="true" />}
        </button>
      </div>
      <div className="ai-composer-note">
        <span>Device actions require review.</span>
        <span className="ai-keyboard-hint">Enter ↵ · Shift+Enter new line · ↑/↓ history</span>
      </div>
    </form>
  );
}

export default function AskAIWidget({ variant = 'compact', className = '' }) {
  const c = useAIConversation(variant);
  const scrollRef = useRef(null);
  const bottomRef = useRef(null);
  const inputRef = useRef(null);
  const [stickToBottom, setStickToBottom] = useState(true);
  const messages = c.messages.length
    ? c.messages
    : c.response
      ? [
          {
            role: 'assistant',
            content: c.response,
            trust: c.trust,
            routing: c.routing,
            sources: c.sources,
            proposal: c.proposal,
          },
        ]
      : [];

  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  };

  const jumpToLatest = () => {
    scrollToBottom();
    setStickToBottom(true);
  };

  // Track whether the bottom sentinel is visible (i.e. the user is pinned to
  // the latest message). IntersectionObserver avoids the programmatic-scroll
  // race a plain onScroll handler suffers from. Falls back to a scroll listener
  // where IntersectionObserver is unavailable (e.g. jsdom).
  useEffect(() => {
    const root = scrollRef.current;
    const sentinel = bottomRef.current;
    if (!root || !sentinel) return undefined;
    if (typeof IntersectionObserver === 'undefined') {
      const onScroll = () => {
        const atBottom = root.scrollHeight - root.scrollTop - root.clientHeight < 80;
        setStickToBottom(atBottom);
      };
      root.addEventListener('scroll', onScroll, { passive: true });
      return () => root.removeEventListener('scroll', onScroll);
    }
    const observer = new IntersectionObserver(([entry]) => setStickToBottom(entry.isIntersecting), {
      root,
      threshold: 0,
      rootMargin: '0px 0px 80px 0px',
    });
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, []);

  // During streaming, keep pinned to the bottom as each chunk arrives. Guarded
  // by `loading` so the delayed post-completion SSE events (memory_written,
  // completed) no longer yank the view back down while the user scrolls up.
  useLayoutEffect(() => {
    if (stickToBottom && c.loading) scrollToBottom();
  }, [c.loading, c.streamText, c.activity, c.loadingMessage, stickToBottom]);

  // Settle once when the run completes (release the view to the user after).
  useEffect(() => {
    if (!c.loading && stickToBottom) scrollToBottom();
  }, [c.loading, stickToBottom]);

  const newConversation = () => {
    c.clearHistory();
    setStickToBottom(true);
    inputRef.current?.focus();
  };

  const choosePrompt = (prompt) => {
    c.setQuery(prompt);
    inputRef.current?.focus();
  };

  const showEmpty = messages.length === 0 && !c.loading && !c.error && !c.cancelled;

  return (
    <section
      className={`ai-assistant ${className}`.trim()}
      data-variant={variant}
      aria-label="HOMEPOT AI assistant"
    >
      <header className="ai-header">
        <h2>
          <Sparkles aria-hidden="true" />
          HOMEPOT AI
        </h2>
        <div className="ai-header-actions">
          <ProviderStatus provider={c.llmProvider} />
          <button
            type="button"
            className="ai-icon-action"
            onClick={newConversation}
            disabled={c.loading}
            aria-label="New conversation"
            title="New conversation (keeps prior transcripts)"
          >
            <SquarePen aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="ai-conversation-wrap">
        <div ref={scrollRef} className="ai-conversation" role="region" aria-label="Conversation">
          {showEmpty && <EmptyConversation prompts={c.suggestedPrompts} onSelect={choosePrompt} />}
          {messages.map((message, index) => (
            <ConversationMessage key={index} message={message} />
          ))}
          {c.loading && (
            <ActiveRun
              query={c.query}
              loadingMessage={c.loadingMessage}
              activity={c.activity}
              streamText={c.streamText}
              slowHint={c.slowHint}
            />
          )}
          {c.error && <ErrorNotice error={c.error} />}
          {c.cancelled && <CancelledNotice cancelConfirmed={c.cancelConfirmed} />}
          <div ref={bottomRef} className="ai-bottom-sentinel" aria-hidden="true" />
        </div>
        {!stickToBottom && (
          <button type="button" className="ai-jump-latest" onClick={jumpToLatest}>
            <ArrowDown aria-hidden="true" />
            Latest
          </button>
        )}
      </div>
      <Composer c={c} inputRef={inputRef} />
    </section>
  );
}
