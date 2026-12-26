// SPDX-License-Identifier: GPL-3.0-or-later
// İnternet radyosunu çalan ayrı süreç: gjs -m radio-player.js ADRES SES
// GNOME Shell'in içinde çalışmaz; bozuk bir yayın masaüstünü etkilemez.
//
// Girdi:  her satırda yeni ses düzeyi (0-100). Girdi kapanınca süreç sona erer.
// Çıktı:  her satırda bir JSON: {state}, {title}, {station} ya da {error}.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GioUnix from 'gi://GioUnix';
import Gst from 'gi://Gst?version=1.0';
import Soup from 'gi://Soup?version=3.0';
import System from 'system';

import {isPlaylist, isStreamUrl, parsePlaylist} from './radio.js';

const RETRY_DELAY = 3; // sn
const MAX_RETRIES = 5;
const PLAYLIST_LIMIT = 64 * 1024;

const loop = new GLib.MainLoop(null, false);
let player = null;
let playing = false;
let retries = 0;
let retryId = 0;
let volume = 0.5;
let lastTitle = null;
let lastStation = null;

function send(message) {
    print(JSON.stringify(message));
}

function fail(text) {
    send({error: text});
    loop.quit();
}

function setVolume(text) {
    const percent = Number(text);
    if (!Number.isFinite(percent))
        return;
    // Kulağın algısına yakın olsun diye küp eğrisi
    volume = Math.pow(Math.max(0, Math.min(100, percent)) / 100, 3);
    player?.set_property('volume', volume);
}

function onTags(tags) {
    const [hasStation, station] = tags.get_string('organization');
    if (hasStation && station !== lastStation) {
        lastStation = station;
        send({station});
    }
    const [hasTitle, title] = tags.get_string('title');
    if (hasTitle && title !== lastTitle) {
        lastTitle = title;
        send({title});
    }
}

function retryOrFail(text) {
    if (retryId)
        return;
    player.set_state(Gst.State.NULL);
    // Hiç çalmamış adres büyük olasılıkla yanlıştır; kopan yayın ise yeniden denenir
    if (!playing || retries >= MAX_RETRIES) {
        fail(text);
        return;
    }
    retries++;
    send({state: 'connecting'});
    retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, RETRY_DELAY, () => {
        retryId = 0;
        player.set_state(Gst.State.PLAYING);
        return GLib.SOURCE_REMOVE;
    });
}

function onMessage(message) {
    switch (message.type) {
    case Gst.MessageType.TAG:
        onTags(message.parse_tag());
        break;
    case Gst.MessageType.BUFFERING:
        if (!retryId)
            player.set_state(message.parse_buffering() < 100 ? Gst.State.PAUSED : Gst.State.PLAYING);
        break;
    case Gst.MessageType.STATE_CHANGED:
        if (message.src === player) {
            const [, state] = message.parse_state_changed();
            if (state === Gst.State.PLAYING) {
                playing = true;
                retries = 0;
                send({state: 'playing'});
            }
        }
        break;
    case Gst.MessageType.CLOCK_LOST:
        player.set_state(Gst.State.PAUSED);
        player.set_state(Gst.State.PLAYING);
        break;
    case Gst.MessageType.EOS:
        retryOrFail('Yayın sona erdi');
        break;
    case Gst.MessageType.ERROR: {
        const [error] = message.parse_error();
        printerr(`Atölye radyo: ${error.message}`);
        retryOrFail(error.matches(Gst.StreamError, Gst.StreamError.CODEC_NOT_FOUND) ||
            error.matches(Gst.CoreError, Gst.CoreError.MISSING_PLUGIN)
            ? 'Bu yayının ses biçimi desteklenmiyor' : 'Yayına bağlanılamadı');
        break;
    }
    }
}

// .m3u ve .pls dosyaları yayının kendisi değildir; içindeki ilk adres çalınır.
async function resolve(url) {
    if (!isPlaylist(url))
        return url;
    const session = new Soup.Session({timeout: 15, user_agent: 'Atolye'});
    const stream = await session.send_async(
        Soup.Message.new('GET', url), GLib.PRIORITY_DEFAULT, null);
    const bytes = await stream.read_bytes_async(PLAYLIST_LIMIT, GLib.PRIORITY_DEFAULT, null);
    stream.close(null);
    return parsePlaylist(new TextDecoder().decode(bytes.toArray()));
}

function readVolumes(input) {
    input.read_line_async(GLib.PRIORITY_DEFAULT, null, (_stream, result) => {
        let line = null;
        try {
            [line] = input.read_line_finish_utf8(result);
        } catch (e) {
            printerr(`Atölye radyo: ${e.message}`);
        }
        if (line === null) {
            loop.quit(); // Kabuk kapandı ya da çalmayı bıraktı
            return;
        }
        setVolume(line);
        readVolumes(input);
    });
}

async function start(url) {
    let uri = null;
    try {
        uri = await resolve(url);
    } catch (e) {
        printerr(`Atölye radyo: ${e.message}`);
    }
    if (!uri) {
        fail('Yayına bağlanılamadı');
        return;
    }
    player = Gst.ElementFactory.make('playbin', 'radio');
    if (!player) {
        fail('GStreamer eklentileri kurulu değil');
        return;
    }
    Gst.util_set_object_arg(player, 'flags', 'audio+soft-volume');
    player.set_property('uri', uri);
    player.set_property('volume', volume);
    const bus = player.get_bus();
    bus.add_signal_watch();
    bus.connect('message', (_bus, message) => onMessage(message));
    if (player.set_state(Gst.State.PLAYING) === Gst.StateChangeReturn.FAILURE)
        fail('Yayına bağlanılamadı');
}

Gio._promisify(Soup.Session.prototype, 'send_async', 'send_finish');
Gio._promisify(Gio.InputStream.prototype, 'read_bytes_async', 'read_bytes_finish');
GLib.set_prgname('atolye-radio');
GLib.set_application_name('Atölye Radyo'); // ses ayarlarında görünen ad
Gst.init(null);

const [address, level] = ARGV;
if (!isStreamUrl(address ?? '')) {
    send({error: 'Yayın adresi geçersiz'});
    System.exit(1);
}
setVolume(level);
readVolumes(new Gio.DataInputStream({
    base_stream: new GioUnix.InputStream({fd: 0, close_fd: false}),
}));
send({state: 'connecting'});
start(address);
loop.run();
player?.set_state(Gst.State.NULL);
