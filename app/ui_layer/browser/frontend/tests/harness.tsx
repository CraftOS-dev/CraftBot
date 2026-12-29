// Development-only fixture: exercises the real chat message and preview, without
// a model/provider or a live CraftBot database. Vite does not bundle it for release.
import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { configureStore } from '@reduxjs/toolkit'
import { Provider } from 'react-redux'
import ui, { setUiState } from '../src/store/slices/uiSlice'
import agent from '../src/store/slices/agentSlice'
import messages from '../src/store/slices/messagesSlice'
import { UI_STATE, createUiPersistenceMiddleware, loadPersistedUiState } from '../src/store/uiState'
import { ChatWorkspace, type BrowserPanelMode, type PanelLayout } from '../src/components/ChatWorkspace/ChatWorkspace'
import { ChatMessageItem } from '../src/pages/Chat/ChatMessage'
import type { GenerativeUIArtifact, ChatCardContent, ChatMessage, CardAnswer, EmailCard, QuestionAnswer } from '../src/types'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'
import cooking from './fixtures/cooking.html?raw'
import weather from './fixtures/weather.html?raw'
import design from './fixtures/design.html?raw'

export const store = configureStore({ reducer: { ui, agent, messages }, preloadedState: { ui: loadPersistedUiState(), agent: { ...agent(undefined, { type: '@@init' }), profilePictureUrl: 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"%3E%3Ccircle cx="16" cy="16" r="14" fill="%23FF4F18"/%3E%3C/svg%3E' } }, middleware: getDefault => getDefault().concat(createUiPersistenceMiddleware()) })
const examples: Record<string, GenerativeUIArtifact> = {
  Cooking: { id: 'cooking', title: 'Cooking guide', html: cooking, revision: 1, connect_origins: [] },
  Weather: { id: 'weather', title: 'Weather explorer', html: weather, revision: 1, connect_origins: ['https://api.open-meteo.com', 'https://geocoding-api.open-meteo.com'] },
  Design: { id: 'design', title: 'Design playground', html: design, revision: 1, connect_origins: [] },
}
function Harness() {
  const [artifact, setArtifact] = useState<GenerativeUIArtifact | null>(() => new URLSearchParams(location.search).has('empty') ? null : examples.Cooking)
  const [visible, setVisible] = useState(true)
  const [messageVisible, setMessageVisible] = useState(true)
  const [history, setHistory] = useState<GenerativeUIArtifact[]>([])
  const [sessionId, setSessionId] = useState('demo')
  // A stand-in for the chat's own browser (the real one needs the backend).
  const [withBrowser, setWithBrowser] = useState(false)
  const browser: BrowserPanelMode | undefined = withBrowser ? {
    running: true,
    browsing: false,
    render: () => <div style={{ display: 'flex', flexDirection: 'column', height: '100%', padding: 10 }}>
      <strong>Fake browser</strong>
      <input aria-label="Fake page" />
    </div>,
  } : undefined
  // An Agent App's chat panel stacks the panel above the chat.
  const [layout, setLayout] = useState<PanelLayout>('side')
  // Revisions the user closed (the backend keeps only a marker for them).
  const [closedKeys, setClosedKeys] = useState<Set<string>>(new Set())
  useEffect(() => {
    const receive = (event: Event) => setArtifact((event as CustomEvent<GenerativeUIArtifact>).detail)
    const receiveHistory = (event: Event) => setHistory((event as CustomEvent<GenerativeUIArtifact[]>).detail)
    window.addEventListener('fixture-history', receiveHistory)
    const changeLanguage = (event: Event) => { void i18n.changeLanguage((event as CustomEvent<string>).detail) }
    window.addEventListener('fixture-artifact', receive)
    window.addEventListener('fixture-language', changeLanguage)
    return () => {
      window.removeEventListener('fixture-artifact', receive)
      window.removeEventListener('fixture-history', receiveHistory)
      window.removeEventListener('fixture-language', changeLanguage)
    }
  }, [])
  const artifacts = artifact ? [...history, artifact] : history
  const messages: ChatMessage[] = artifacts.map((item, index) => ({
    sender: 'CraftBot', content: item.title, style: 'agent', timestamp: index + 1, messageId: item.id + item.revision, sessionId,
    uiArtifact: closedKeys.has(`${item.id}:${item.revision}`)
      ? { id: item.id, title: item.title, revision: item.revision, closed: true as const }
      : item,
  }))
  const closeOutput = (id: string) => setClosedKeys(keys => new Set([
    ...keys,
    ...artifacts.filter(item => item.id === id).map(item => `${item.id}:${item.revision}`),
  ]))
  return <main style={{ width: '100%', height: '100dvh', display: 'flex', flexDirection: 'column', minHeight: 0, fontFamily: 'system-ui', color: 'var(--text-primary)' }}>
    <p style={{ color: 'var(--text-secondary)', fontSize: 12, textTransform: 'uppercase', letterSpacing: '.1em' }}>CraftBot · development preview</p>
    <h1 style={{ fontSize: 20, margin: '10px 0' }}>An answer you can use.</h1>
    <p>Explore three frontend-only answers. Every control runs in the preview.</p>
    <nav style={{ padding: '0 16px', display: 'flex', flexWrap: 'wrap', gap: 8, margin: '12px 0' }}>
      {Object.entries(examples).map(([name, value]) => <button key={name} onClick={() => setArtifact(value)}>{name}</button>)}
      <button onClick={() => setVisible(value => !value)}>{visible ? 'Leave preview' : 'Return to preview'}</button>
      <button onClick={() => setMessageVisible(value => !value)}>{messageVisible ? 'Hide message' : 'Show message'}</button>
      <button onClick={() => setSessionId(value => value === 'demo' ? 'other' : 'demo')}>Switch session</button>
      <button disabled={!artifact} onClick={() => setArtifact(value => value && ({ ...value, revision: value.revision + 1 }))}>Revise interface</button>
      <button onClick={() => setWithBrowser(value => !value)}>{withBrowser ? 'Remove browser' : 'Add browser'}</button>
      <button onClick={() => store.dispatch(setUiState(UI_STATE.chat.panelMode(sessionId), 'browser'))}>Agent starts browsing</button>
      <button onClick={() => setLayout(value => value === 'side' ? 'stacked' : 'side')}>{layout === 'side' ? 'Stack panel' : 'Panel beside chat'}</button>
    </nav>
    <div style={{ flex: 1, minHeight: 0 }}>
      {visible && <ChatWorkspace messages={messages} sessionId={sessionId} browser={browser} layout={layout} onCloseOutput={closeOutput}><div style={{ padding: 18 }}>{messageVisible && messages.map(message => <ChatMessageItem key={message.messageId} message={message} onOpenFile={() => {}} onOpenFolder={() => {}} />)}</div></ChatWorkspace>}
    </div>
  </main>
}
// Agent messages asking questions, as the chat renders them: one question,
// a set of three (the second a checklist), then a checklist alone. Sending
// records the answers the way the server does; "Write in the chat instead"
// closes every open set.
function QuestionHarness() {
  const [sent, setSent] = useState<{ id: string; answers: QuestionAnswer[] }[]>([])
  const [closed, setClosed] = useState(false)
  const asked: ChatMessage[] = [
    {
      messageId: 'single', sessionId: 'demo', sender: 'CraftBot', style: 'agent', timestamp: 1,
      content: 'Your X account is connected. I can read your timeline and draft posts that go out only when you approve them.',
      questions: [{ question: 'Want me to start with something there?', options: ['Summarize trends', 'Review recent posts'], allowFreeText: true }],
    },
    {
      messageId: 'set', sessionId: 'demo', sender: 'CraftBot', style: 'agent', timestamp: 2,
      content: 'A few details before I draft the plan.',
      questions: [
        { question: 'Question 1?', options: ['Choice 1A', 'Choice 1B'], allowFreeText: true },
        { question: 'Question 2?', options: ['Choice 2A', 'Choice 2B', 'Choice 2C'], allowFreeText: true, multiSelect: true },
        { question: 'Question 3?', options: ['Choice 3A', 'Choice 3B'], allowFreeText: false },
      ],
    },
    {
      messageId: 'checklist', sessionId: 'demo', sender: 'CraftBot', style: 'agent', timestamp: 3,
      content: 'Nice: a 4-10 person team, pre-revenue, and distribution is the main bottleneck.',
      questions: [{
        question: 'What have you tried so far for distribution?',
        options: ['Open source / GitHub', 'Social media / content', 'Communities and forums', 'Outreach to companies', 'Not much yet'],
        allowFreeText: true,
        multiSelect: true,
      }],
    },
  ]
  const messages = asked.map((message): ChatMessage => {
    const done = sent.find(item => item.id === message.messageId)
    if (done) return { ...message, questionResponse: { answers: done.answers } }
    if (closed) return { ...message, questionResponse: { answers: message.questions!.map(() => null), closed: true } }
    return message
  })
  const send = (id: string, answers: QuestionAnswer[]) => setSent(items => [...items, { id, answers }])
  return <main style={{ width: 600, padding: 20 }}>
    {messages.map(message => <ChatMessageItem key={message.messageId} message={message} onOpenFile={() => {}} onOpenFolder={() => {}} onQuestionSend={send} />)}
    <button onClick={() => setClosed(true)}>Write in the chat instead</button>
    <output aria-label="Sent answers">{JSON.stringify(sent)}</output>
  </main>
}
// Cards the agent shows with show_card, as the server sends them.
function CardHarness() {
  const [chosen, setChosen] = useState<string[]>([])
  const card = (id: string, content: string, value: ChatCardContent): ChatMessage => ({
    messageId: id, sessionId: 'demo', sender: 'CraftBot', style: 'agent', timestamp: 1, content,
    uiArtifact: { id, title: value.data.title, revision: 1, closed: true, card: value },
  })
  // The server's side of an email card: a real one sends the email.
  const [email, setEmail] = useState<EmailCard>({ title: '', to: '', subject: 'Meeting moved', body: '', status: 'open', error: '' })
  const [emails, setEmails] = useState<CardAnswer[]>([])
  const onEmailCard = (_: string, answer: CardAnswer) => {
    setEmails(items => [...items, answer])
    setEmail(value => answer.decision === 'send' ? { ...value, ...answer.values, status: 'sent' } : { ...value, status: 'discarded' })
  }
  const messages = [
    card('email', 'Fill in the rest and press Send.', { type: 'email', data: email }),
    card('numbers', 'Your EMI is about ₹20,758 a month.', { type: 'numbers', data: { title: '₹10 lakh loan, 9% for 5 years', items: [
      { label: 'Monthly payment', value: '₹20,758', note: 'for 60 months', trend: null },
      { label: 'Total interest', value: '₹2,45,501', note: '', trend: null },
      { label: 'Total payment', value: '₹12,45,501', note: 'loan + interest', trend: null },
    ] } }),
    card('comparison', 'Plan A fits you better.', { type: 'comparison', data: { title: 'Plan A or Plan B', options: ['Plan A', 'Plan B'], rows: [
      { label: 'Price', values: ['₹499 a month', '₹299 a month'], best: [1] },
      { label: 'Storage', values: ['100 GB', '20 GB'], best: [0] },
      { label: 'Works offline', values: [true, false], best: [0] },
    ], pick: 0, reason: 'You said you work offline.' } }),
  ]
  return <main style={{ width: Number(new URLSearchParams(location.search).get('width') ?? 600), padding: 20 }}>
    {messages.map(message => <ChatMessageItem key={message.messageId} message={message} onOpenFile={() => {}} onOpenFolder={() => {}} onCardChoose={option => setChosen(items => [...items, option])} onCardAnswer={onEmailCard} />)}
    <output aria-label="Emails">{JSON.stringify(emails)}</output>
    <output aria-label="Chosen options">{JSON.stringify(chosen)}</output>
  </main>
}
createRoot(document.getElementById('root')!).render(<Provider store={store}>{new URLSearchParams(location.search).has('cards') ? <CardHarness /> : new URLSearchParams(location.search).has('questions') ? <QuestionHarness /> : <Harness />}</Provider>)
