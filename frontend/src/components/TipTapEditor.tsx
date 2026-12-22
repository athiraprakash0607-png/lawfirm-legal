"use client";

import { useEffect, useRef } from "react";
import { Extension } from "@tiptap/core";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";

const BlockIdExtension = Extension.create({
  name: "blockId",
  addGlobalAttributes() {
    return [
      {
        types: ["paragraph", "heading", "listItem", "bulletList", "orderedList"],
        attributes: {
          block_id: {
            default: null,
          },
        },
      },
    ];
  },
});

interface TipTapEditorProps {
  initialContent: any;
  editable: boolean;
  onContentChange: (json: any, selectedText: string, activeBlockId: string | null) => void;
  onSelectionChange: (selectedText: string, activeBlockId: string | null) => void;
  externalContent?: any;
}

export default function TipTapEditor({
  initialContent,
  editable,
  onContentChange,
  onSelectionChange,
  externalContent,
}: TipTapEditorProps) {
  const suppressNextUpdate = useRef(false);

  const editor = useEditor({
    extensions: [StarterKit, BlockIdExtension],
    content: initialContent,
    editable,
    immediatelyRender: false,
    editorProps: {
      attributes: {
        class:
          "prose prose-sm max-w-none min-h-[460px] rounded-b-xl bg-white p-5 focus:outline-none text-slate-900",
      },
    },
    onUpdate({ editor: ed }) {
      if (suppressNextUpdate.current) {
        suppressNextUpdate.current = false;
        return;
      }
      const { from, to } = ed.state.selection;
      const selected = ed.state.doc.textBetween(from, to, " ");
      const parentAttrs = ed.state.selection.$from.parent?.attrs || {};
      onContentChange(ed.getJSON(), selected, parentAttrs.block_id || null);
    },
    onSelectionUpdate({ editor: ed }) {
      const { from, to } = ed.state.selection;
      const selected = ed.state.doc.textBetween(from, to, " ");
      const parentAttrs = ed.state.selection.$from.parent?.attrs || {};
      onSelectionChange(selected, parentAttrs.block_id || null);
    },
  });

  useEffect(() => {
    if (editor && externalContent) {
      suppressNextUpdate.current = true;
      editor.commands.setContent(externalContent, false);
    }
  }, [editor, externalContent]);

  useEffect(() => {
    if (editor) {
      editor.setEditable(editable);
    }
  }, [editor, editable]);

  if (!editor) {
    return <div className="p-6 text-xs text-slate-500">Loading editor...</div>;
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center gap-1 border-b border-slate-200 bg-slate-50 px-3 py-2 rounded-t-xl">
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
          className={`rounded px-2 py-1 text-xs font-semibold ${
            editor.isActive("heading", { level: 1 }) ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          H1
        </button>
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}
          className={`rounded px-2 py-1 text-xs font-semibold ${
            editor.isActive("heading", { level: 2 }) ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          H2
        </button>
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleBold().run()}
          className={`rounded px-2 py-1 text-xs font-bold ${
            editor.isActive("bold") ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          B
        </button>
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleItalic().run()}
          className={`rounded px-2 py-1 text-xs italic ${
            editor.isActive("italic") ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          I
        </button>
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleBulletList().run()}
          className={`rounded px-2 py-1 text-xs ${
            editor.isActive("bulletList") ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          • Bullet
        </button>
        <button
          type="button"
          disabled={!editable}
          onClick={() => editor.chain().focus().toggleOrderedList().run()}
          className={`rounded px-2 py-1 text-xs ${
            editor.isActive("orderedList") ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
          } disabled:opacity-40`}
        >
          1. List
        </button>
      </div>
      <EditorContent editor={editor} />
    </div>
  );
}
