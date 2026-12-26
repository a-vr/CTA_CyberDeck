"use strict";
/* Drag-to-reorder for the favorites list.
 *
 * You press and drag the ⠿ handle on a card. The card follows your finger (or mouse), the other
 * cards slide out of the way, and when you let go the new order is saved. It uses Pointer Events,
 * so one code path handles touch and mouse. Only the handle starts a drag, which keeps normal
 * swiping on the rest of the card free for scrolling the list.
 *
 * app.js provides: state.dragging (blocks redraws mid-drag) and onReordered(ids) (saves the order).
 */

let drag = null;            // the drag in progress, or null
const EDGE_PX = 56;         // how close to the list's top/bottom edge before it auto-scrolls
const MAX_SCROLL_PX = 16;   // auto-scroll speed per frame at the very edge

function startDrag(event, favId) {
  if (drag || (event.pointerType === "mouse" && event.button !== 0)) return;
  const list = $("fav-list");
  const cards = [...list.querySelectorAll(":scope > .card")];
  const index = cards.findIndex((card) => card.dataset.id === String(favId));
  if (index < 0 || cards.length < 2) return;           // nothing to reorder
  event.preventDefault();

  const handle = event.currentTarget;
  handle.setPointerCapture(event.pointerId);
  const listTop = list.getBoundingClientRect().top;
  const geometry = cards.map((card) => {               // where every card sits before we move anything
    const box = card.getBoundingClientRect();
    return { top: box.top - listTop + list.scrollTop, height: box.height };
  });
  drag = {
    list, cards, geometry, index, handle, target: index,
    gap: parseFloat(getComputedStyle(cards[0]).marginBottom) || 0,
    startY: event.clientY, lastY: event.clientY, startScroll: list.scrollTop, frame: null,
  };
  state.dragging = true;
  cards.forEach((card, i) => card.classList.add(i === index ? "dragging" : "making-room"));
  handle.addEventListener("pointermove", onDragMove);
  handle.addEventListener("pointerup", onDragEnd);
  handle.addEventListener("pointercancel", onDragCancel);
  drag.frame = requestAnimationFrame(dragFrame);
}

function onDragMove(event) {
  if (drag) drag.lastY = event.clientY;
}

/** Runs every frame while dragging: auto-scroll near the edges, then position all the cards. */
function dragFrame() {
  if (!drag) return;
  const box = drag.list.getBoundingClientRect();
  if (drag.lastY < box.top + EDGE_PX) {
    drag.list.scrollTop -= MAX_SCROLL_PX * Math.min(1, (box.top + EDGE_PX - drag.lastY) / EDGE_PX);
  } else if (drag.lastY > box.bottom - EDGE_PX) {
    drag.list.scrollTop += MAX_SCROLL_PX * Math.min(1, (drag.lastY - (box.bottom - EDGE_PX)) / EDGE_PX);
  }
  layoutDrag();
  drag.frame = requestAnimationFrame(dragFrame);
}

function layoutDrag() {
  const { cards, geometry, index, gap } = drag;
  const mine = geometry[index];
  const first = geometry[0].top;
  const last = geometry[geometry.length - 1];
  // How far the dragged card has moved, including any scrolling since the drag began.
  const wanted = drag.lastY - drag.startY + (drag.list.scrollTop - drag.startScroll);
  const lowest = first - mine.top;                              // furthest up it can go
  const highest = last.top + last.height - mine.height - mine.top;   // furthest down it can go
  const dy = Math.max(lowest, Math.min(highest, wanted));

  // Its new slot = how many of the other cards have their middle above the dragged card's middle.
  // Dragged right to either end of the list means that end (an exact tie there would round wrong).
  const middle = mine.top + dy + mine.height / 2;
  const others = cards.map((_, i) => i).filter((i) => i !== index);
  let target = others.filter((i) => geometry[i].top + geometry[i].height / 2 < middle).length;
  if (wanted >= highest) target = others.length;
  else if (wanted <= lowest) target = 0;
  drag.target = target;

  // Lay the cards out in that order and slide each one to where it would sit.
  const order = others.slice();
  order.splice(target, 0, index);
  let top = first;
  for (const i of order) {
    if (i !== index) cards[i].style.transform = `translateY(${top - geometry[i].top}px)`;
    top += geometry[i].height + gap;
  }
  cards[index].style.transform = `translateY(${dy}px)`;
}

/** Stop the drag and put every card's styling back. Returns what the drag looked like. */
function endDrag() {
  const finished = drag;
  cancelAnimationFrame(finished.frame);
  finished.handle.removeEventListener("pointermove", onDragMove);
  finished.handle.removeEventListener("pointerup", onDragEnd);
  finished.handle.removeEventListener("pointercancel", onDragCancel);
  finished.cards.forEach((card) => { card.style.transform = ""; card.classList.remove("dragging", "making-room"); });
  drag = null;
  state.dragging = false;
  return finished;
}

function onDragEnd() {
  if (!drag) return;
  layoutDrag();                                        // settle on the final position first
  const { cards, index, target } = drag;
  const ids = cards.map((card) => Number(card.dataset.id));
  ids.splice(target, 0, ids.splice(index, 1)[0]);      // move the dragged id to its new slot
  endDrag();
  if (target !== index) onReordered(ids);              // app.js: redraw and save
  else redrawIfNeeded();
}

function onDragCancel() {                              // e.g. the browser took over the touch
  if (!drag) return;
  endDrag();
  redrawIfNeeded();
}

/** A refresh that arrived mid-drag was held back; draw it now. */
function redrawIfNeeded() {
  if (state.renderPending) { state.renderPending = false; renderFavorites(); }
}
