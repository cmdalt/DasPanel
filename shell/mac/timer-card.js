// SPDX-License-Identifier: GPL-3.0-or-later
// Masaüstündeki Timer kartının içeriği: menüdekiyle aynı kadran, kalan süre ve bitiş saati.

import Clutter from 'gi://Clutter';
import St from 'gi://St';

import {DIAL_SIZE, dialTexts, paintDial} from './timer-view.js';

export class TimerCard {
    constructor(getState) {
        this._getState = getState;
        this._ratio = 1;

        this.actor = new St.Widget({
            layout_manager: new Clutter.BinLayout(),
            x_expand: true,
            y_expand: true,
        });
        this._area = new St.DrawingArea({x_expand: true, y_expand: true});
        this._area.connect('repaint', area => paintDial(area, this._getState()));
        this.actor.add_child(this._area);

        const center = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        const label = styleClass => new St.Label({
            style_class: styleClass,
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._total = label('atolye-timer-caption');
        this._time = label('atolye-timer-time');
        this._endRow = new St.BoxLayout({x_align: Clutter.ActorAlign.CENTER});
        this._bell = new St.Icon({
            icon_name: 'preferences-system-notifications-symbolic',
            style_class: 'atolye-timer-caption',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._end = label('atolye-timer-caption');
        this._endRow.add_child(this._bell);
        this._endRow.add_child(this._end);
        for (const child of [this._total, this._time, this._endRow])
            center.add_child(child);
        this.actor.add_child(center);
        this.sync();
    }

    // Kartın mantıksal kenar uzunluğu; yazılar kadranla aynı oranda büyür.
    setSize(size) {
        this._ratio = size / DIAL_SIZE;
        const px = value => `${Math.max(1, Math.round(value * this._ratio))}px`;
        this._total.set_style(`font-size: ${px(15)};`);
        this._end.set_style(`font-size: ${px(15)};`);
        this._bell.set_style(`icon-size: ${px(14)};`);
        this._endRow.set_style(`spacing: ${px(6)};`);
        this._styleTime();
        this._area.queue_repaint();
    }

    _styleTime() {
        const base = this._getState().remaining >= 3600 ? 36 : 46;
        const style = `font-size: ${Math.round(base * this._ratio)}px;`;
        if (this._time.get_style() !== style)
            this._time.set_style(style);
    }

    sync() {
        const state = this._getState();
        const texts = dialTexts(state);
        this._total.text = texts.total;
        this._time.text = texts.time;
        this._end.text = texts.end;
        this._bell.visible = state.state === 'running';
        this._styleTime();
        this._area.queue_repaint();
    }
}
