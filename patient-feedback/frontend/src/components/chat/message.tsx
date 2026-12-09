"use client";

import React from "react";
import ReactMarkdown from "react-markdown";
import { Avatar } from "../avatar";

// Line breaks become markdown hard breaks. Numbered lines are escaped so
// markdown keeps our numbering instead of renumbering an ordered list.
// (The old version also wrapped the output in whitespace-pre-wrap, which
// rendered every line break twice.)
function formatMessage(content?: string) {
  return (content ?? "")
    .replace(/^(\d+)\.\s/gm, "$1\\. ")
    .replace(/\n/g, "  \n");
}

export default function Bubble({
  message,
}: {
  message: { id: string; role: string; content: string; mode?: "text" | "voice" };
}) {
  return (
    <div className="flex gap-3 my-4 text-gray-600 text-sm flex-1">
      <Avatar className="w-8 h-8 shrink-0">
        <div className="rounded-full bg-gray-100 border p-1">
          {message.role === "user" ? (
            <svg stroke="none" fill="black" strokeWidth="0" viewBox="0 0 16 16" height="20" width="20"
                 xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
              <path d="M8 8a3 3 0 100-6 3 3 0 000 6zm2-3a2 2 0 11-4 0 2 2 0 014 0zm4 8c0 1-1 1-1 1H3s-1 0-1-1 1-4 6-4 6 3 6 4zm-1-.004c-.001-.246-.154-.986-.832-1.664C11.516 10.68 10.289 10 8 10c-2.29 0-3.516.68-4.168 1.332-.678.678-.83 1.418-.832 1.664h10z" />
            </svg>
          ) : (
            <svg stroke="none" fill="black" strokeWidth="1.5" viewBox="0 0 24 24" aria-hidden="true"
                 height="20" width="20" xmlns="http://www.w3.org/2000/svg">
              <path strokeLinecap="round" strokeLinejoin="round"
                    d="M9.813 15.904L9 18.75l-.813-2.846a4.5 4.5 0 00-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 003.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 003.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 00-3.09 3.09z" />
            </svg>
          )}
        </div>
      </Avatar>

      <div className="leading-relaxed min-w-0">
        <span className="block font-bold text-gray-700 mb-1">
          {message.role === "user" ? "You" : "AI"}
          {message.mode === "voice" && <span className="ml-2 text-xs font-normal text-gray-400">voice</span>}
        </span>
        <div className="break-words [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_p]:mb-2">
          <ReactMarkdown
            // Links open in a new tab (the transcript lives in memory and a
            // same-tab navigation wiped it); remote images are never loaded
            components={{ a: (props) => <a {...props} target="_blank" rel="noopener noreferrer" className="text-blue-600 underline" /> }}
            disallowedElements={["img"]}
          >
            {formatMessage(message.content)}
          </ReactMarkdown>
        </div>
      </div>
    </div>
  );
}
