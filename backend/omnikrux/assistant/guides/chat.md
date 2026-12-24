---
title: "Chat"
---
# Chat

Chat is the assistant on a page of its own. Open it from **Chat** in the rail, or open the assistant window (Alt+A shows it or puts it away) and choose **Open as a page**. The address is `#/assistant`, and `#/assistant/<id>` for one chat. The window and the page share the same chats, models and changes (see [OmniKrux assistant](https://omnikrux.com/docs/user/assistant)).

## Your chats

The list on the left holds **Favourites**, your folders, then **Today**, **Yesterday**, **Last 7 days** and **Older**. **Archived** is a closed group at the end. Each heading opens and closes when you select it, and a search opens every group so a hit is never hidden. Search finds words in titles and messages (Alt+S). **New chat** is Alt+N. The three dots next to a chat open **Rename**, **Add to favourites**, **Move to a folder**, **Archive**, **Save as a file** and **Delete**. Chats are deleted after the number of days an administrator sets under **Rules for everyone**; the line under the list says how many, for the people who may read that setting.

## Asking

Enter sends, Shift+Enter starts a new line, and Esc stops the answer. While it answers you can type one more message: it waits above the box as **Next** and is sent when the answer ends. Press the Up Arrow in an empty box to edit your last message and ask again. **Try again** and **New chat from here** sit under each answer.

## Files

Add files or pictures with the plus button, by dropping them or by pasting: 5 files, 5 MB each, 10 MB together. PDF files cannot be read yet: copy the text and paste it.

## Model

The model name in the box opens the list, grouped by provider. A model from a provider an administrator marked as running on this machine or your own network says "Your text stays on this machine". The small bar beside the model, with a percentage, shows how full the chat is for that model. When it gets full the oldest messages no longer reach the model: **Shorten** replaces them with a summary, and you can still read them on the page.

## Uses my apps, or Just chat

One button in the box switches between two states and shows the current one. **Uses my apps** reads your apps and can prepare changes. **Just chat** only talks: it reads no Kubernetes, Monitoring or other app.

## Private chat

On a new chat, **Private** keeps it in this tab only. It cannot prepare changes, is not saved, and is gone when you close the tab (leaving asks first). **Save as text** still works.

## Changes

A change the assistant prepares waits for your review. A bar says "N changes wait for your review", and **Review** opens it beside the chat. How to review and apply them is in [OmniKrux assistant](https://omnikrux.com/docs/user/assistant#review-the-changes-it-prepares).
