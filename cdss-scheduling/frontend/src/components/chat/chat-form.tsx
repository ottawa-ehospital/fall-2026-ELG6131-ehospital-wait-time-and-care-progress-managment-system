"use client";

import { Textarea } from "@/components/textarea";
import { MicIcon } from "../icons/mic-icon";
import { Button } from "../button";

interface SendFormProps {
  input: string;
  handleSubmit: (event: React.FormEvent<HTMLFormElement>) => void;
  isLoading: boolean;
  handleInputChange: (event: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onMicClick: () => void;
}

export default function SendForm({
  input,
  handleSubmit,
  isLoading,
  handleInputChange,
  onMicClick,
}: SendFormProps) {
  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      // Enter used to bypass the disabled Send button while a reply was pending
      if (input.trim() && !isLoading) {
        handleSubmit(event as unknown as React.FormEvent<HTMLFormElement>);
      }
    }
  };

  return (
    <form onSubmit={handleSubmit} className="flex items-center justify-center w-full space-x-2">
      <div className="relative w-full max-w-xs">
        <Textarea
          value={input}
          onChange={handleInputChange}
          onKeyDown={handleKeyDown}
          aria-label="Message"
          className="pr-9 resize-none min-h-[20px] h-10"
          placeholder="Type a message..."
        />
        <button
          type="button"
          onClick={onMicClick}
          aria-label="Switch to voice mode"
          className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-gray-500 hover:text-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500 rounded"
        >
          <MicIcon className="h-4 w-4" />
        </button>
      </div>

      <Button className="h-10" type="submit" disabled={isLoading}>
        {isLoading ? (
          <div className="flex gap-2 items-center">
            <span className="h-3 w-3 animate-spin rounded-full border-2 border-gray-800 border-t-transparent" aria-hidden="true" /> Loading...
          </div>
        ) : (
          "Send"
        )}
      </Button>
    </form>
  );
}
