#              .';:cc;.
#            .,',;lol::c.
#            ;';lddddlclo
#            lcloxxoddodxdool:,.
#            cxdddxdodxdkOkkkkkkkd:.
#          .ldxkkOOOOkkOO000Okkxkkkkx:.
#        .lddxkkOkOOO0OOO0000Okxxxxkkkk:
#       'ooddkkkxxkO0000KK00Okxdoodxkkkko
#      .ooodxkkxxxOO000kkkO0KOxolooxkkxxkl
#      lolodxkkxxkOx,.      .lkdolodkkxxxO.
#      doloodxkkkOk           ....   .,cxO;
#      ddoodddxkkkk:         ,oxxxkOdc'..o'
#      :kdddxxxxd,  ,lolccldxxxkkOOOkkkko,
#       lOkxkkk;  :xkkkkkkkkOOO000OOkkOOk.
#        ;00Ok' 'O000OO0000000000OOOO0Od.
#         .l0l.;OOO000000OOOOOO000000x,
#            .'OKKKK00000000000000kc.
#               .:ox0KKKKKKK0kdc,.
#                      ...
#
# Author: peppe8o (Giuseppe Cassibba)
# Blog: https://peppe8o.com

# p8o-pico: single-file MicroPython utilities

class _HttpDevice:
    """Shared Wi-Fi and minimal HTTP server helpers for trusted local networks."""

    def connect_wifi(self, ssid, password, country='IT', power_save=False,
                     timeout=20, verbose=False, reset=False):
        import network
        import rp2
        import time

        if timeout <= 0:
            raise ValueError('timeout must be positive')

        def log(*args):
            if verbose:
                print('[Wi-Fi]', *args)

        def status_text():
            code = self._wlan.status()
            names = ('STAT_IDLE', 'STAT_CONNECTING', 'STAT_WRONG_PASSWORD',
                     'STAT_NO_AP_FOUND', 'STAT_CONNECT_FAIL', 'STAT_GOT_IP')
            name = next((n for n in names if getattr(network, n, None) == code), 'UNKNOWN')
            return '%s (%s)' % (name, code)

        rp2.country(country)
        self._wlan = network.WLAN(network.STA_IF)
        log('Country:', country, '| SSID:', repr(ssid))

        if reset:
            log('Resetting Wi-Fi interface')
            self._wlan.active(False)
            time.sleep_ms(200)

        self._wlan.active(True)
        log('Interface active:', self._wlan.active())

        if not self._wlan.isconnected():
            log('Connecting; timeout:', timeout, 'seconds')
            try:
                self._wlan.connect(ssid, password)
                start = time.ticks_ms()
                last_log = -1000
                while not self._wlan.isconnected():
                    elapsed = time.ticks_diff(time.ticks_ms(), start)
                    if elapsed - last_log >= 1000:
                        log('Elapsed: %.1f s | Status: %s' % (elapsed / 1000, status_text()))
                        last_log = elapsed
                    if elapsed >= timeout * 1000:
                        final_status = status_text()
                        log('Timed out | Final status:', final_status)
                        self._wlan.disconnect()
                        raise RuntimeError('Wi-Fi connection timed out: ' + final_status)
                    time.sleep_ms(200)
            except Exception as error:
                log('Connection error:', repr(error))
                raise
        else:
            log('Reusing existing connection; credentials not revalidated')

        config = self._wlan.ifconfig()
        self.ip_address = config[0]
        log('Connected | IP:', config[0], '| Mask:', config[1], '| Gateway:', config[2], '| DNS:', config[3])
        try:
            log('RSSI:', self._wlan.status('rssi'))
        except (OSError, ValueError, AttributeError):
            pass
        return self.ip_address

    @staticmethod
    def _decode_query(text):
        result = bytearray()
        index = 0
        while index < len(text):
            if text[index] == '%':
                if index + 2 >= len(text):
                    raise ValueError('Incomplete URL escape')
                result.append(int(text[index + 1:index + 3], 16))
                index += 3
            else:
                result.append(32 if text[index] == '+' else ord(text[index]))
                index += 1
        return result.decode()

    @staticmethod
    def _read_headers(client):
        import time

        data = bytearray()
        start = time.ticks_ms()
        while b'\r\n\r\n' not in data:
            remaining = 3000 - time.ticks_diff(time.ticks_ms(), start)
            if remaining <= 0 or len(data) >= 2048:
                raise ValueError('Incomplete or oversized request')
            client.settimeout(remaining / 1000)
            chunk = client.recv(min(512, 2048 - len(data)))
            if not chunk:
                raise ValueError('Client disconnected')
            data.extend(chunk)
        return bytes(data)

    def _handle_target(self, target):
        raise NotImplementedError

    def _serve_client(self, client):
        try:
            request = self._read_headers(client)
            target = request.split(b'\r\n', 1)[0].split()[1].decode('ascii')
            self._handle_target(target)
            status, body = '200 OK', 'success\n'
        except (ValueError, IndexError, UnicodeError):
            status, body = '400 Bad Request', 'error\n'

        response = (
            'HTTP/1.1 ' + status + '\r\n'
            'Content-Type: text/plain; charset=utf-8\r\n'
            'Content-Length: ' + str(len(body)) + '\r\n'
            'Cache-Control: no-store\r\n'
            'Connection: close\r\n\r\n' + body
        )
        client.settimeout(3)
        client.write(response.encode())

    def serve(self, port=80):
        import socket

        if not hasattr(self, '_wlan') or not self._wlan.isconnected():
            raise RuntimeError('Call connect_wifi() before serve()')

        server = socket.socket()
        try:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(('0.0.0.0', port))
            server.listen(3)
            print('Web server listening on http://%s:%d' % (self._wlan.ifconfig()[0], port))
            while True:
                client = None
                try:
                    client, _ = server.accept()
                    self._serve_client(client)
                except Exception as error:
                    print('Request error:', repr(error))
                finally:
                    if client is not None:
                        try:
                            client.close()
                        except OSError:
                            pass
        except KeyboardInterrupt:
            print('Server stopped')
        finally:
            server.close()


class _AutoCommandHttpMixin:
    """Expose public `web_<name>` methods automatically over HTTP query strings."""

    _CMD_PREFIX = 'web_'

    @classmethod
    def _split_top_level(cls, text):
        parts = []
        buf = []
        paren = 0
        bracket = 0
        quote = None
        for ch in text:
            if ch in ("'", '"') and quote is None:
                quote = ch
                buf.append(ch)
            elif ch == quote:
                quote = None
                buf.append(ch)
            elif quote is None and ch == '(':
                paren += 1
                buf.append(ch)
            elif quote is None and ch == ')':
                paren -= 1
                buf.append(ch)
            elif quote is None and ch == '[':
                bracket += 1
                buf.append(ch)
            elif quote is None and ch == ']':
                bracket -= 1
                buf.append(ch)
            elif quote is None and paren == 0 and bracket == 0 and ch == ',':
                parts.append(''.join(buf))
                buf = []
            else:
                buf.append(ch)
        if quote is not None or paren != 0 or bracket != 0:
            raise ValueError('Unclosed quote, parenthesis, or bracket')
        parts.append(''.join(buf))
        return parts

    @classmethod
    def _parse_atom(cls, token):
        token = token.strip()
        if not token:
            raise ValueError('Empty argument')
        if (token.startswith("'") and token.endswith("'")) or (
            token.startswith('"') and token.endswith('"')
        ):
            return token[1:-1]
        if token.startswith('[') and token.endswith(']'):
            inner = token[1:-1].strip()
            if not inner:
                return []
            return [cls._parse_atom(item) for item in cls._split_top_level(inner)]
        if token.startswith('(') and token.endswith(')'):
            inner = token[1:-1].strip()
            if not inner:
                return ()
            return tuple(cls._parse_atom(item) for item in cls._split_top_level(inner))
        if '.' in token:
            return float(token)
        return int(token)

    @classmethod
    def _parse_args(cls, raw_args):
        raw = raw_args.strip()
        if not raw:
            return []
        return [cls._parse_atom(part) for part in cls._split_top_level(raw)]

    def _handle_target(self, target):
        if not target.startswith('/?'):
            raise ValueError('Missing command')
        decoded = self._decode_query(target[2:]).strip()
        if '(' not in decoded or not decoded.endswith(')'):
            raise ValueError('Invalid command syntax')
        name, rest = decoded.split('(', 1)
        name = name.strip()
        if not name or name.startswith('_'):
            raise ValueError('Invalid command name')

        handler = getattr(self, self._CMD_PREFIX + name, None)
        if not callable(handler):
            raise ValueError('Unknown command')

        args = self._parse_args(rest[:-1])
        handler(*args)


class LedBar:
    """Ten segments ordered highest to lowest; one resistor per segment."""
    def __init__(self, pins, common_anode=True):
        from machine import Pin
        pins = tuple(pins)
        if len(pins) != 10 or len(set(pins)) != 10:
            raise ValueError('Expected ten distinct GPIO numbers')
        self.common_anode = bool(common_anode)
        self._leds = [Pin(pin, Pin.OUT, value=int(self.common_anode)) for pin in pins]

    def led_bar_show(self, pattern):
        """Display ten binary states; 1 always means on."""
        pattern = tuple(pattern)
        if len(pattern) != 10 or any(v not in (0, 1) for v in pattern):
            raise ValueError('Expected ten binary states')
        for led, state in zip(self._leds, pattern):
            led.value(not state if self.common_anode else state)

    def led_bar_percentage(self, percentage):
        """One segment per completed 10 percent, filling from the bottom."""
        if type(percentage) is not int or not 0 <= percentage <= 100:
            raise ValueError('Expected an integer from 0 to 100')
        self.led_bar_show([int(percentage >= t) for t in (100,90,80,70,60,50,40,30,20,10)])

    def off(self):
        self.led_bar_show([0] * 10)

    def on(self):
        self.led_bar_show([1] * 10)

    def cycle(self, delay_ms=50, cycles=None):
        """Blocking local animation; always switch off on exit."""
        import time
        if type(delay_ms) is not int or delay_ms < 0:
            raise ValueError('delay_ms must be a nonnegative integer')
        if cycles is not None and (type(cycles) is not int or cycles < 1):
            raise ValueError('cycles must be None or a positive integer')
        completed = 0
        try:
            while cycles is None or completed < cycles:
                for index in range(10):
                    pattern = [0] * 10
                    pattern[index] = 1
                    self.led_bar_show(pattern)
                    time.sleep_ms(delay_ms)
                completed += 1
        finally:
            self.off()


class WebLedBar(LedBar):
    """HTTP LED control for trusted local networks; no authentication/TLS."""
    def connect_wifi(self, ssid, password, country='IT', power_save=False,
                     timeout=20, verbose=False, reset=False):
        """Connect and return the IP. Log status without exposing password.

        reset=True explicitly disables/re-enables the interface before joining.
        Timeout applies to the connection wait after connect() returns.
        """
        import network
        import rp2
        import time
        if timeout <= 0:
            raise ValueError('timeout must be positive')
        def log(*args):
            if verbose:
                print('[Wi-Fi]', *args)
        def status_text():
            code = self._wlan.status()
            names = ('STAT_IDLE', 'STAT_CONNECTING', 'STAT_WRONG_PASSWORD',
                     'STAT_NO_AP_FOUND', 'STAT_CONNECT_FAIL', 'STAT_GOT_IP')
            name = next((n for n in names if getattr(network, n, None) == code), 'UNKNOWN')
            return '%s (%s)' % (name, code)
        rp2.country(country)
        self._wlan = network.WLAN(network.STA_IF)
        log('Country:', country, '| SSID:', repr(ssid))
        if reset:
            log('Resetting Wi-Fi interface')
            self._wlan.active(False)
            time.sleep_ms(200)
        self._wlan.active(True)
        log('Interface active:', self._wlan.active())
        if not self._wlan.isconnected():
            log('Connecting; timeout:', timeout, 'seconds')
            try:
                self._wlan.connect(ssid, password)
                start = time.ticks_ms()
                last_log = -1000
                while not self._wlan.isconnected():
                    elapsed = time.ticks_diff(time.ticks_ms(), start)
                    if elapsed - last_log >= 1000:
                        log('Elapsed: %.1f s | Status: %s' % (elapsed / 1000, status_text()))
                        last_log = elapsed
                    if elapsed >= timeout * 1000:
                        final_status = status_text()
                        log('Timed out | Final status:', final_status)
                        self._wlan.disconnect()
                        raise RuntimeError('Wi-Fi connection timed out: ' + final_status)
                    time.sleep_ms(200)
            except Exception as error:
                log('Connection error:', repr(error))
                raise
        else:
            log('Reusing existing connection; credentials not revalidated')
        config = self._wlan.ifconfig()
        self.ip_address = config[0]
        log('Connected | IP:', config[0], '| Mask:', config[1], '| Gateway:', config[2], '| DNS:', config[3])
        try:
            log('RSSI:', self._wlan.status('rssi'))
        except (OSError, ValueError, AttributeError):
            pass
        return self.ip_address

    @staticmethod
    def _decode_query(text):
        result = bytearray()
        index = 0
        while index < len(text):
            if text[index] == '%':
                if index + 2 >= len(text):
                    raise ValueError('Incomplete URL escape')
                result.append(int(text[index + 1:index + 3], 16))
                index += 3
            else:
                result.append(32 if text[index] == '+' else ord(text[index]))
                index += 1
        return result.decode()

    def _execute_command(self, target):
        if not target.startswith('/?'):
            raise ValueError('Missing command')
        name, argument = self._decode_query(target[2:]).strip().split('(', 1)
        if not argument.endswith(')'):
            raise ValueError('Missing closing parenthesis')
        argument = argument[:-1].strip()
        if name == 'led_bar_show':
            if not (argument.startswith('[') and argument.endswith(']')):
                raise ValueError('Expected a list')
            self.led_bar_show([int(item) for item in argument[1:-1].split(',')])
        elif name == 'led_bar_percentage':
            self.led_bar_percentage(int(argument))
        else:
            raise ValueError('Unknown command')

    @staticmethod
    def _read_headers(client):
        import time
        data = bytearray()
        start = time.ticks_ms()
        while b'\r\n\r\n' not in data:
            remaining = 3000 - time.ticks_diff(time.ticks_ms(), start)
            if remaining <= 0 or len(data) >= 2048:
                raise ValueError('Incomplete or oversized request')
            client.settimeout(remaining / 1000)
            chunk = client.recv(min(512, 2048 - len(data)))
            if not chunk:
                raise ValueError('Client disconnected')
            data.extend(chunk)
        return bytes(data)

    def _serve_client(self, client):
        try:
            request = self._read_headers(client)
            target = request.split(b'\r\n', 1)[0].split()[1].decode('ascii')
            self._execute_command(target)
            status, body = '200 OK', 'success'
        except (ValueError, IndexError, UnicodeError):
            status, body = '400 Bad Request', 'error'
        response = ('HTTP/1.1 ' + status + '\r\n'
                    'Content-Type: text/plain; charset=utf-8\r\n'
                    'Content-Length: ' + str(len(body)) + '\r\n'
                    'Cache-Control: no-store\r\n'
                    'Connection: close\r\n\r\n' + body)
        client.settimeout(3)
        client.write(response.encode())

    def serve(self, port=80):
        """Serve until interrupted; cycle() is not exposed over HTTP."""
        import socket
        if not hasattr(self, '_wlan') or not self._wlan.isconnected():
            raise RuntimeError('Call connect_wifi() before serve()')
        server = socket.socket()
        try:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(('0.0.0.0', port))
            server.listen(3)
            print('Web server listening on http://%s' % (self._wlan.ifconfig()[0]))
            while True:
                client = None
                try:
                    client, address = server.accept()
                    self._serve_client(client)
                except Exception as error:
                    print('Request error:', repr(error))
                finally:
                    if client is not None:
                        try:
                            client.close()
                        except OSError:
                            pass
        except KeyboardInterrupt:
            print('Server stopped')
        finally:
            server.close()


class NeoPixel:
    """WS2812B / NeoPixel strip helper for Raspberry Pi Pico (MicroPython)."""

    _ORDERS = {
        'RGB': (0, 1, 2),
        'GRB': (1, 0, 2),
        'BGR': (2, 1, 0),
    }

    def __init__(self, gp, num_leds, brightness=1.0, order='RGB', auto_write=False):
        from machine import Pin
        import neopixel

        if type(gp) is not int or gp < 0:
            raise ValueError('gp must be a nonnegative integer GPIO number')
        if type(num_leds) is not int or num_leds < 1:
            raise ValueError('num_leds must be a positive integer')
        valid_brightness = self._validate_brightness(brightness)
        order_key = order.upper()
        if order_key not in self._ORDERS:
            raise ValueError('Unsupported order; use one of: ' + ', '.join(self._ORDERS))

        self.gp = gp
        self.num_leds = num_leds
        self.brightness = valid_brightness
        self.order = order_key
        self.auto_write = bool(auto_write)

        self._order_map = self._ORDERS[order_key]
        self._pin = Pin(gp, Pin.OUT)
        self._np = neopixel.NeoPixel(self._pin, num_leds)
        self._buffer = [(0, 0, 0)] * num_leds
        self.show()

    @staticmethod
    def _validate_brightness(value):
        if type(value) not in (int, float) or not 0.0 <= float(value) <= 1.0:
            raise ValueError('brightness must be a number between 0.0 and 1.0')
        return float(value)

    @staticmethod
    def _validate_color(color):
        if not isinstance(color, (tuple, list)) or len(color) != 3:
            raise ValueError('Expected an (r, g, b) tuple or list')
        r, g, b = color
        if any(type(c) is not int or not 0 <= c <= 255 for c in (r, g, b)):
            raise ValueError('RGB channels must be integers from 0 to 255')
        return (r, g, b)

    @staticmethod
    def _scale_color(color, factor):
        return (
            int(round(color[0] * factor)),
            int(round(color[1] * factor)),
            int(round(color[2] * factor)),
        )

    def _encode_color(self, color):
        scaled = self._scale_color(self._validate_color(color), self.brightness)
        return tuple(scaled[i] for i in self._order_map)

    def set_brightness(self, brightness):
        """Set brightness (0.0 to 1.0) without losing logical buffer colors."""
        self.brightness = self._validate_brightness(brightness)
        if self.auto_write:
            self.show()

    def show(self):
        """Push logical buffer to the NeoPixel strip."""
        for i, rgb in enumerate(self._buffer):
            self._np[i] = self._encode_color(rgb)
        self._np.write()

    def __len__(self):
        return self.num_leds

    def __getitem__(self, index):
        return self._buffer[index]

    def __setitem__(self, index, color):
        if isinstance(index, slice):
            start, stop, step = index.indices(self.num_leds)
            indices = range(start, stop, step)
            if isinstance(color, (tuple, list)) and len(color) == 3 and all(type(c) is int for c in color):
                valid = self._validate_color(color)
                for i in indices:
                    self._buffer[i] = valid
            else:
                items = list(color)
                if len(items) != len(indices):
                    raise ValueError('Slice assignment length mismatch')
                for i, c in zip(indices, items):
                    self._buffer[i] = self._validate_color(c)
        else:
            if type(index) is not int or not -self.num_leds <= index < self.num_leds:
                raise IndexError('LED index out of range')
            self._buffer[index] = self._validate_color(color)
        if self.auto_write:
            self.show()

    def set_pixel(self, index, color):
        self[index] = color

    def fill(self, color):
        """Fill all LEDs with a single (r, g, b) color."""
        valid = self._validate_color(color)
        self._buffer = [valid] * self.num_leds
        if self.auto_write:
            self.show()

    def off(self):
        """Turn all LEDs off."""
        self.fill((0, 0, 0))
        self.show()

    def on(self, color=(255, 255, 255)):
        """Turn all LEDs on with a solid color."""
        self.fill(color)
        self.show()

    def percentage(self, percentage, color=(0, 255, 0), bg_color=(0, 0, 0)):
        """Light up LEDs proportionally from 0 to 100 percent."""
        if type(percentage) is not int or not 0 <= percentage <= 100:
            raise ValueError('Expected an integer from 0 to 100')
        valid_fg = self._validate_color(color)
        valid_bg = self._validate_color(bg_color)
        lit = int(round((percentage / 100) * self.num_leds))
        for i in range(self.num_leds):
            self._buffer[i] = valid_fg if i < lit else valid_bg
        self.show()

    @staticmethod
    def hsv_to_rgb(hue, sat=1.0, val=1.0):
        """Convert hue [0..360), saturation [0..1], value [0..1] to (r, g, b)."""
        h = float(hue) % 360.0
        s = max(0.0, min(1.0, float(sat)))
        v = max(0.0, min(1.0, float(val)))
        if s == 0.0:
            c = int(round(v * 255))
            return (c, c, c)
        sector = h / 60.0
        i = int(sector)
        f = sector - i
        p = v * (1.0 - s)
        q = v * (1.0 - s * f)
        t = v * (1.0 - s * (1.0 - f))
        if i == 0:
            r, g, b = v, t, p
        elif i == 1:
            r, g, b = q, v, p
        elif i == 2:
            r, g, b = p, v, t
        elif i == 3:
            r, g, b = p, q, v
        elif i == 4:
            r, g, b = t, p, v
        else:
            r, g, b = v, p, q
        return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))

    @staticmethod
    def _validate_anim_args(delay_ms, cycles):
        if type(delay_ms) is not int or delay_ms < 0:
            raise ValueError('delay_ms must be a nonnegative integer')
        if cycles is not None and (type(cycles) is not int or cycles < 1):
            raise ValueError('cycles must be None or a positive integer')

    def _run_cycles(self, cycles, step_fn):
        completed = 0
        try:
            while cycles is None or completed < cycles:
                step_fn()
                completed += 1
        finally:
            self.off()

    def chase(self, color=(0, 128, 255), delay_ms=50, cycles=None, tail=2):
        """Running pixel with optional fading tail; switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(tail) is not int or tail < 0:
            raise ValueError('tail must be a nonnegative integer')
        self._validate_anim_args(delay_ms, cycles)

        def step():
            for head in range(self.num_leds):
                self._buffer = [(0, 0, 0)] * self.num_leds
                for t in range(tail + 1):
                    idx = head - t
                    if 0 <= idx < self.num_leds:
                        self._buffer[idx] = self._scale_color(valid, (tail + 1 - t) / (tail + 1))
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def pulse(self, color=(255, 120, 0), delay_ms=20, steps=40, cycles=None):
        """Smooth breathing / fade-in and fade-out effect; switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(steps) is not int or steps < 2:
            raise ValueError('steps must be an integer >= 2')
        self._validate_anim_args(delay_ms, cycles)
        levels = list(range(0, steps + 1)) + list(range(steps - 1, -1, -1))

        def step():
            for step_val in levels:
                self._buffer = [self._scale_color(valid, step_val / steps)] * self.num_leds
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def rainbow_cycle(self, delay_ms=20, cycles=None, step=1):
        """Rotating rainbow across the strip; switches off on exit."""
        import time

        if type(step) is not int or step < 1:
            raise ValueError('step must be a positive integer')
        self._validate_anim_args(delay_ms, cycles)
        state = [0]

        def step_fn():
            offset = state[0]
            for _ in range(360 // step):
                for i in range(self.num_leds):
                    hue = (offset + (i * 360 / self.num_leds)) % 360.0
                    self._buffer[i] = self.hsv_to_rgb(hue, 1.0, 1.0)
                self.show()
                offset = (offset + step) % 360
                time.sleep_ms(delay_ms)
            state[0] = offset

        self._run_cycles(cycles, step_fn)

    def scanner(self, color=(255, 40, 0), delay_ms=45, cycles=None, width=2):
        """Bouncing point/bar (Larson scanner) across the LEDs; switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(width) is not int or width < 1:
            raise ValueError('width must be a positive integer')
        self._validate_anim_args(delay_ms, cycles)
        positions = list(range(self.num_leds)) + list(range(self.num_leds - 2, 0, -1)) or [0]

        def step():
            for pos in positions:
                self._buffer = [(0, 0, 0)] * self.num_leds
                for offset in range(width):
                    idx = pos + offset
                    if 0 <= idx < self.num_leds:
                        self._buffer[idx] = self._scale_color(valid, (width - offset) / width)
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def spinner(self, color=(0, 200, 255), delay_ms=55, cycles=None, tail=4):
        """Continuous circular spin with a fading tail; switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(tail) is not int or tail < 0:
            raise ValueError('tail must be a nonnegative integer')
        self._validate_anim_args(delay_ms, cycles)

        def step():
            for head in range(self.num_leds):
                self._buffer = [(0, 0, 0)] * self.num_leds
                for t in range(tail + 1):
                    idx = (head - t) % self.num_leds
                    self._buffer[idx] = self._scale_color(valid, (tail + 1 - t) / (tail + 1))
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def theater_chase(self, color=(255, 180, 0), delay_ms=80, cycles=None, spacing=3):
        """Marquee / theater chase effect with fixed step; switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(spacing) is not int or spacing < 2:
            raise ValueError('spacing must be an integer >= 2')
        self._validate_anim_args(delay_ms, cycles)

        def step():
            for shift in range(spacing):
                self._buffer = [(0, 0, 0)] * self.num_leds
                for i in range(shift, self.num_leds, spacing):
                    self._buffer[i] = valid
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def twinkle(self, color=(255, 220, 140), bg_color=(0, 0, 0), delay_ms=90, cycles=None, count=3):
        """Random sparkling LEDs over a background color; switches off on exit."""
        import random
        import time

        valid_fg = self._validate_color(color)
        valid_bg = self._validate_color(bg_color)
        if type(count) is not int or count < 1:
            raise ValueError('count must be a positive integer')
        self._validate_anim_args(delay_ms, cycles)
        steps_per_cycle = max(self.num_leds, 10)
        lit = min(count, self.num_leds)

        def step():
            for _ in range(steps_per_cycle):
                self._buffer = [valid_bg] * self.num_leds
                chosen = set()
                while len(chosen) < lit:
                    chosen.add(random.randrange(self.num_leds))
                for idx in chosen:
                    self._buffer[idx] = valid_fg
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def wipe(self, color=(0, 220, 120), delay_ms=60, cycles=None, clear_each=True):
        """Progressively fill LEDs one by one; switches off on exit."""
        import time

        valid = self._validate_color(color)
        self._validate_anim_args(delay_ms, cycles)

        def step():
            if clear_each:
                self._buffer = [(0, 0, 0)] * self.num_leds
            for i in range(self.num_leds):
                self._buffer[i] = valid
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def flash(self, color=(255, 255, 255), delay_ms=150, cycles=None, pulses=2):
        """Repeated blink/flash pulses (e.g. double flash); switches off on exit."""
        import time

        valid = self._validate_color(color)
        if type(pulses) is not int or pulses < 1:
            raise ValueError('pulses must be a positive integer')
        self._validate_anim_args(delay_ms, cycles)

        def step():
            for _ in range(pulses):
                self._buffer = [valid] * self.num_leds
                self.show()
                time.sleep_ms(delay_ms)
                self._buffer = [(0, 0, 0)] * self.num_leds
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)

    def vu_meter(self, low_color=(0, 220, 0), mid_color=(255, 180, 0), high_color=(255, 30, 0),
                 delay_ms=70, cycles=None):
        """Dynamic oscillating bar level across the LEDs; switches off on exit."""
        import random
        import time

        c_low = self._validate_color(low_color)
        c_mid = self._validate_color(mid_color)
        c_high = self._validate_color(high_color)
        self._validate_anim_args(delay_ms, cycles)
        steps_per_cycle = max(self.num_leds * 2, 16)
        state = [0]

        def step():
            level = state[0]
            for _ in range(steps_per_cycle):
                level = max(0, min(self.num_leds, level + random.randint(-2, 2)))
                self._buffer = [(0, 0, 0)] * self.num_leds
                for i in range(level):
                    ratio = i / max(1, self.num_leds - 1)
                    if ratio < 0.5:
                        self._buffer[i] = c_low
                    elif ratio < 0.8:
                        self._buffer[i] = c_mid
                    else:
                        self._buffer[i] = c_high
                self.show()
                time.sleep_ms(delay_ms)
            state[0] = level

        self._run_cycles(cycles, step)

    def gradient_shift(self, color_a=(0, 120, 255), color_b=(255, 0, 140), delay_ms=45, cycles=None):
        """Smooth two-color gradient scrolling across the LEDs; switches off on exit."""
        import time

        a = self._validate_color(color_a)
        b = self._validate_color(color_b)
        self._validate_anim_args(delay_ms, cycles)
        half = max(1, self.num_leds / 2)
        state = [0]

        def step():
            offset = state[0]
            for _ in range(self.num_leds):
                for i in range(self.num_leds):
                    idx = (i + offset) % self.num_leds
                    dist = idx if idx <= half else (self.num_leds - idx)
                    t = min(1.0, dist / half)
                    self._buffer[i] = (
                        int(round(a[0] + (b[0] - a[0]) * t)),
                        int(round(a[1] + (b[1] - a[1]) * t)),
                        int(round(a[2] + (b[2] - a[2]) * t)),
                    )
                self.show()
                offset = (offset + 1) % self.num_leds
                time.sleep_ms(delay_ms)
            state[0] = offset

        self._run_cycles(cycles, step)

    def police(self, color_a=(255, 0, 0), color_b=(0, 60, 255), delay_ms=110, cycles=None):
        """Alternating two-color alert flash across halves; switches off on exit."""
        import time

        a = self._validate_color(color_a)
        b = self._validate_color(color_b)
        self._validate_anim_args(delay_ms, cycles)
        half = self.num_leds // 2

        def step():
            for state in (0, 1):
                self._buffer = [(0, 0, 0)] * self.num_leds
                for i in range(self.num_leds):
                    if state == 0 and i < half:
                        self._buffer[i] = a
                    elif state == 1 and i >= half:
                        self._buffer[i] = b
                self.show()
                time.sleep_ms(delay_ms)

        self._run_cycles(cycles, step)


class WebNeoPixel(_AutoCommandHttpMixin, _HttpDevice, NeoPixel):
    """HTTP NeoPixel control with automatic `web_*` command discovery."""

    def web_off(self):
        self.off()

    def web_on(self, color=(255, 255, 255)):
        self.on(color)

    def web_fill(self, color):
        self.fill(color)
        self.show()

    def web_set_pixel(self, index, color):
        self.set_pixel(index, color)
        self.show()

    def web_percentage(self, pct, color=(0, 255, 0), bg_color=(0, 0, 0)):
        self.percentage(pct, color=color, bg_color=bg_color)

    def web_brightness(self, value):
        self.set_brightness(value)
        self.show()