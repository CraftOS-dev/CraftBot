// Development-only fixture: the cards of show_card, with made-up data.
import React, { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { configureStore } from '@reduxjs/toolkit'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import ui from '../src/store/slices/uiSlice'
import agentApp from '../src/store/slices/agentAppSlice'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { ChatCard } from '../src/components/Chat/ChatCard'
import type { CardAnswer, ChatCardContent } from '../src/types'
import '../src/i18n/config'
import '../src/styles/global.css'

const cards: ChatCardContent[] = [
  { type: 'chart', data: { title: 'Monthly spending', kind: 'bar', labels: ['Sep', 'Oct', 'Nov', 'Dec'], values: [12000, 15500, 11000, 18000], prefix: '₹', suffix: '', x_label: 'Month', y_label: 'Expenses' } },
  { type: 'chart', data: { title: 'Monthly expenses', kind: 'line', labels: ['Sep', 'Oct', 'Nov', 'Dec'], values: [12000, 15500, 11000, 18000], prefix: '₹', suffix: '' } },
  { type: 'chart', data: { title: 'Profit by month', kind: 'bar', labels: ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug'], values: [250000, -80000, 120000, 410000, 380000, -150000, 90000, 520000], prefix: '$', suffix: '' } },
  { type: 'table', data: { title: 'Orders', columns: ['Name', 'City', 'Orders'], rows: [['Asha', 'Delhi', 42], ['Vikram', 'Pune', 31], ['Neha', 'Jaipur', 118]] } },
  { type: 'links', data: { title: 'Solar panels', items: [{ title: 'How solar panels work', url: 'https://example.com/a', note: 'A short guide' }, { title: 'Buying guide', url: 'https://example.org/b', note: '' }] } },
  { type: 'issue', data: { title: 'Fix chat table layout', app: 'github', key: '#12', url: 'https://github.com/a/b/pull/12', state: 'open', note: 'Waiting for review' } },
  { type: 'connect', data: { title: '', app: 'google_calendar', reason: 'To add your meeting' } },
  { type: 'form', data: { title: 'Book a train', fields: [{ label: 'From', kind: 'text', options: [], value: 'Ghaziabad' }, { label: 'To', kind: 'text', options: [], value: '' }, { label: 'Class', kind: 'select', options: ['Sleeper', '3A', '2A'], value: '' }] } },
  { type: 'event', data: { title: '', name: 'Team sync', date: '2026-12-30', start: '16:00', end: '16:30', people: 'priya@example.com', status: 'open', error: '' } },
  { type: 'message', data: { title: '', app: 'WhatsApp', to: 'Aman', text: 'Running 10 minutes late, please start without me.', post: false } },
  { type: 'message', data: { title: '', app: 'X', to: '', text: 'CraftBot can now answer with cards.', post: true } },
  { type: 'mascot', data: { title: '', mood: 'happy' } },
  { type: 'mascot', data: { title: '', mood: 'sorry' } },
]
function All() {
  const [said, setSaid] = useState<string[]>([])
  const [answers, setAnswers] = useState<CardAnswer[]>([])
  return <main style={{ width: 1500, padding: 20, columns: 3, columnGap: 20 }}>
    {cards.map((card, i) => <div key={i} style={{ breakInside: 'avoid', marginBottom: 20 }}>
      <ChatCard id={`c${i}`} card={card} onSay={text => setSaid(s => [...s, text])} onAnswer={(_, a) => setAnswers(s => [...s, a])} />
    </div>)}
    <output aria-label="Said">{JSON.stringify(said)}</output>
    <output aria-label="Answers">{JSON.stringify(answers)}</output>
  </main>
}
createRoot(document.getElementById('root')!).render(
  <Provider store={configureStore({ reducer: { ui, agentApp } })}><MemoryRouter><ThemeProvider><All /></ThemeProvider></MemoryRouter></Provider>,
)
