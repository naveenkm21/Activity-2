"use client"

import Link from "next/link"
import {
  Activity, ArrowRight, Bot, CheckCircle2, FileSearch, GitBranch, Network, SearchCheck, ShieldCheck, Workflow,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { ThemeToggle } from "@/components/app-shell"
import { useAuth } from "@/lib/auth"

const AGENTS = [
  { icon: SearchCheck, name: "Metric Interpreter", text: "Turns the incident description into a structured problem and checks the reported change against the warehouse." },
  { icon: Network, name: "Dependency Discovery", text: "Builds the lineage graph from dbt, OpenLineage and manual edges and finds every upstream asset of the metric." },
  { icon: GitBranch, name: "Change Investigation", text: "Collects code diffs, schema changes, failed tests, logs, run states and data profiles along the dependency path." },
  { icon: FileSearch, name: "Hypothesis Testing", text: "Forms candidate causes, correlates evidence for and against each one and validates them with read-only SQL." },
  { icon: Bot, name: "Explanation", text: "Writes a traceable report: root cause, propagation path, evidence, uncertainty and recommended actions." },
]

const STEPS = [
  "Register a pipeline: upload a dbt manifest, SQL models, Git history, logs, test results and OpenLineage events, or start from the bundled synthetic revenue pipeline.",
  "Describe the incident, for example “Revenue dropped by 35% on the dashboard on 10 December”.",
  "Watch the five agents work, live, step by step.",
  "Read the report. Every claim links to evidence, and weak evidence is reported as inconclusive.",
]

export default function Landing() {
  const { user } = useAuth()
  return (
    <div className="min-h-dvh bg-background">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-4 py-4 sm:px-6">
        <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
          <span className="flex size-7 items-center justify-center rounded-md bg-primary text-primary-foreground"><Activity className="size-4" /></span>
          PipelineRCA
        </Link>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          {user ? (
            <Button asChild><Link href="/dashboard">Open dashboard</Link></Button>
          ) : (
            <>
              <Button variant="ghost" asChild><Link href="/login">Sign in</Link></Button>
              <Button asChild><Link href="/register">Create account</Link></Button>
            </>
          )}
        </div>
      </header>

      <main>
        <section className="mx-auto max-w-6xl px-4 pt-12 pb-16 sm:px-6 lg:pt-20">
          <div className="max-w-3xl">
            <p className="mb-4 inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs text-muted-foreground">
              <Workflow className="size-3.5" /> Research prototype · Data governance &amp; AI
            </p>
            <h1 className="text-4xl font-semibold tracking-tight text-balance sm:text-5xl">
              Find out <span className="text-primary">why</span> a business metric changed, not just that it changed.
            </h1>
            <p className="mt-5 text-lg text-muted-foreground text-pretty">
              A multi-agent framework for dependency-aware root cause analysis in data engineering pipelines. It follows the metric
              upstream through lineage, collects evidence from code, schemas, logs and data, and tests each hypothesis
              with read-only queries before drawing a conclusion.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Button size="lg" asChild>
                <Link href={user ? "/investigations/new" : "/register"}>{user ? "Start an investigation" : "Try the demo pipeline"} <ArrowRight /></Link>
              </Button>
              <Button size="lg" variant="outline" asChild><Link href={user ? "/pipelines" : "/login"}>{user ? "Explore pipelines" : "Sign in"}</Link></Button>
            </div>
          </div>
        </section>

        <section className="border-y bg-muted/30">
          <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
            <h2 className="text-2xl font-semibold tracking-tight">Five specialised agents</h2>
            <p className="mt-2 max-w-2xl text-muted-foreground">Each agent has one job, writes its findings to the investigation record, and passes structured state to the next.</p>
            <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              {AGENTS.map(({ icon: Icon, name, text }, i) => (
                <Card key={name} className="gap-3">
                  <CardContent className="space-y-2">
                    <div className="flex items-center gap-2">
                      <span className="flex size-8 items-center justify-center rounded-md bg-primary/10 text-primary"><Icon className="size-4" /></span>
                      <span className="text-xs text-muted-foreground">Agent {i + 1}</span>
                    </div>
                    <h3 className="font-medium">{name}</h3>
                    <p className="text-sm text-muted-foreground">{text}</p>
                  </CardContent>
                </Card>
              ))}
            </div>
          </div>
        </section>

        <section className="mx-auto grid max-w-6xl gap-10 px-4 py-14 sm:px-6 lg:grid-cols-2">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">How it works</h2>
            <ol className="mt-6 space-y-4">
              {STEPS.map((s, i) => (
                <li key={i} className="flex gap-3">
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{i + 1}</span>
                  <span className="text-sm text-muted-foreground">{s}</span>
                </li>
              ))}
            </ol>
          </div>
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">Design principles</h2>
            <ul className="mt-6 space-y-3 text-sm">
              {[
                ["Read-only diagnostics", "Agents never modify data or pipelines. Every query is validated (single SELECT, table allow-list, LIMIT) and runs on a read-only connection."],
                ["Evidence before conclusions", "Correlation is not treated as proof. Hypotheses are confirmed only by counterfactual or direct validation."],
                ["Runs locally", "Works without paid APIs. Rule-based agents by default; an optional local LLM (Ollama) or OpenAI-compatible endpoint can enrich the interpretation and narrative."],
                ["Honest uncertainty", "If the evidence is insufficient, the report says the root cause could not be conclusively identified."],
              ].map(([t, d]) => (
                <li key={t} className="flex gap-3">
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-primary" />
                  <span><span className="font-medium">{t}.</span> <span className="text-muted-foreground">{d}</span></span>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="border-t bg-muted/30">
          <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-4 px-4 py-10 sm:flex-row sm:items-center sm:px-6">
            <div>
              <h2 className="text-lg font-semibold">A demo is ready in every new account</h2>
              <p className="flex items-center gap-1.5 text-sm text-muted-foreground"><CheckCircle2 className="size-4 text-emerald-600" />
                Synthetic revenue pipeline with a controlled fault: Raw → Cleaned → Revenue → Daily aggregate → Dashboard.</p>
            </div>
            <Button asChild><Link href={user ? "/investigations/new" : "/register"}>Get started <ArrowRight /></Link></Button>
          </div>
        </section>
      </main>

      <footer className="mx-auto max-w-6xl px-4 py-6 text-xs text-muted-foreground sm:px-6">
        AI-Based Multi-Agent Framework for Dependency-Aware Root Cause Analysis in Data Engineering Pipelines · academic research prototype
      </footer>
    </div>
  )
}
