using System;
using System.IO;
using System.Linq;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.UI;

[RequireComponent(typeof(Canvas))]
public sealed class MiniGameScreen : MonoBehaviour
{
    [Serializable]
    private class Packet
    {
        public int protocol_version = 1;
        public string type;
        public string message_id;
        public string device_id;
        public double timestamp;
        public Payload payload;
    }

    [Serializable]
    private class Payload
    {
        public int state_version;
        public string host_url;
        public bool with_mini_game = true;
        public Pet pet;
        public Battle battle;
        public string button;
        public string @event;
        public string message;
        public string reply_to;
    }

    [Serializable]
    private class Pet
    {
        public string pet_id;
    }

    [Serializable]
    private class Battle
    {
        public string battle_id;
        public string phase;
        public MiniGame mini_game;
        public Player[] players;
        public double deadline;
        public int turn;
        public string winner_player_id;
    }

    [Serializable]
    private class MiniGame
    {
        public string phase;
        public string[] sequence;
        public double deadline;
        public Player[] players;
        public string winner_player_id;
        public string reason;
    }

    [Serializable]
    private class Player
    {
        public string player_id;
        public string name;
        public int next_input_index;
        public int hp;
        public bool has_chosen;
        public bool skill_available;
    }

    private readonly string deviceId = "unity-" + Guid.NewGuid().ToString("N");
    private readonly SemaphoreSlim sendLock = new SemaphoreSlim(1, 1);
    [SerializeField] private string serverUrl = "ws://127.0.0.1:8765";
    private string status = "";
    private string localPetId;
    private string pendingChallengeId;
    private double pendingChallengeUntil;
    private bool touchTest;
    private string pendingInputId;
    private int pendingIndex;
    private double pendingUntil;
    private ClientWebSocket socket;
    private CancellationTokenSource session;
    private Battle battle;
    private int stateVersion = -1;
    private double serverTime;
    private double receivedAt;
    private Font font;
    private Text heading;
    private Text details;
    private Text feedback;
    private InputField addressField;
    private InputField peerAddressField;
    private Button inputMode;
    private Button connect;
    private Button challenge;
    private Button disconnect;
    private HorizontalLayoutGroup controls;
    private Button[] keys;

    private bool Connected => socket?.State == WebSocketState.Open;

    private void OnDestroy() => session?.Cancel();

    private async Task ConnectAsync()
    {
        if (!Uri.TryCreate(serverUrl.Trim(), UriKind.Absolute, out Uri endpoint)
            || (endpoint.Scheme != "ws" && endpoint.Scheme != "wss"))
        {
            status = "Enter a WebSocket URL, including the port.";
            return;
        }

        using var stop = new CancellationTokenSource();
        using var wire = new ClientWebSocket();
        session = stop;
        socket = wire;
        battle = null;
        localPetId = null;
        pendingChallengeId = null;
        pendingInputId = null;
        stateVersion = -1;
        status = "Connecting...";
        Task receive = null;
        Task heartbeat = null;
        try
        {
            using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(stop.Token))
            {
                timeout.CancelAfter(TimeSpan.FromSeconds(5));
                await wire.ConnectAsync(endpoint, timeout.Token);
            }
            PlayerPrefs.SetString("Tamagotchi.ServerUrl", serverUrl);
            status = "Connected";
            await SendAsync(wire, stop.Token, "state_request", new Payload());
            receive = ReceiveAsync(wire, stop.Token);
            heartbeat = SendHeartbeatAsync(wire, stop.Token);
            await (await Task.WhenAny(receive, heartbeat));
            status = "Disconnected";
        }
        catch (OperationCanceledException)
        {
            status = stop.IsCancellationRequested ? "Disconnected" : "Connection timed out";
        }
        catch (Exception error)
        {
            status = "Connection failed: " + error.Message;
        }
        finally
        {
            stop.Cancel();
            wire.Abort();
            if (receive != null && heartbeat != null)
            {
                try { await Task.WhenAll(receive, heartbeat); }
                catch (Exception) { /* The connection is already closed. */ }
            }
            socket = null;
            session = null;
        }
    }

    private void Awake()
    {
        serverUrl = PlayerPrefs.GetString("Tamagotchi.ServerUrl", serverUrl);
        BuildPanel();
    }

    private async Task SendHeartbeatAsync(ClientWebSocket wire, CancellationToken token)
    {
        while (true)
        {
            await SendAsync(wire, token, "ping", new Payload());
            await Task.Delay(1000, token);
        }
    }

    private async Task SendAsync(ClientWebSocket wire, CancellationToken token, string kind, Payload data, string id = null)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(JsonUtility.ToJson(new Packet
        {
            type = kind, message_id = id ?? Guid.NewGuid().ToString("N"), device_id = deviceId,
            timestamp = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, payload = data,
        }));
        await sendLock.WaitAsync(token);
        try { await wire.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, token); }
        finally { sendLock.Release(); }
    }

    private async Task ReceiveAsync(ClientWebSocket wire, CancellationToken token)
    {
        var buffer = new byte[4096];
        using var message = new MemoryStream();
        while (true)
        {
            var frame = await wire.ReceiveAsync(new ArraySegment<byte>(buffer), token);
            if (frame.MessageType == WebSocketMessageType.Close)
                return;
            message.Write(buffer, 0, frame.Count);
            if (message.Length > 65536)
                throw new InvalidDataException("Server message is too large");
            if (!frame.EndOfMessage)
                continue;
            if (frame.MessageType == WebSocketMessageType.Text)
                Apply(JsonUtility.FromJson<Packet>(Encoding.UTF8.GetString(message.GetBuffer(), 0, (int)message.Length)));
            message.SetLength(0);
        }
    }

    private void Apply(Packet packet)
    {
        var data = packet?.payload;
        if (data == null)
            return;

        if (packet.type == "error")
        {
            status = data.message;
            if (data.reply_to == pendingInputId)
                pendingInputId = null;
            if (data.reply_to == pendingChallengeId)
                pendingChallengeId = null;
        }
        else if (packet.type == "state" && data.state_version >= stateVersion)
        {
            stateVersion = data.state_version;
            battle = string.IsNullOrEmpty(data.battle?.battle_id) ? null : data.battle;
            localPetId = string.IsNullOrEmpty(data.pet?.pet_id) ? null : data.pet.pet_id;
            if (pendingChallengeId != null && battle != null)
            {
                pendingChallengeId = null;
                status = "";
            }
            serverTime = packet.timestamp;
            receivedAt = Time.realtimeSinceStartupAsDouble;
            var mini = battle?.mini_game;
            if (mini?.phase != "start" || Progress(mini, localPetId) > pendingIndex)
                pendingInputId = null;
        }
    }

    private async Task SendInputAsync(string kind, Payload data, string id = null)
    {
        try { await SendAsync(socket, session.Token, kind, data, id); }
        catch (Exception error)
        {
            pendingInputId = null;
            if (id == pendingChallengeId)
                pendingChallengeId = null;
            status = "Input could not be sent: " + error.Message;
        }
    }

    private void Challenge()
    {
        if (!Connected || stateVersion < 0 || battle != null || pendingChallengeId != null)
            return;

        string target = peerAddressField.text.Trim();
        if (!Uri.TryCreate(target, UriKind.Absolute, out Uri endpoint)
            || (endpoint.Scheme != "ws" && endpoint.Scheme != "wss") || string.IsNullOrEmpty(endpoint.Host))
        {
            status = "Enter the host Pi WebSocket URL.";
            return;
        }

        PlayerPrefs.SetString("Tamagotchi.PeerHostUrl", target);
        pendingChallengeId = Guid.NewGuid().ToString("N");
        pendingChallengeUntil = Time.realtimeSinceStartupAsDouble + 8;
        status = "Contacting the host Pi...";
        _ = SendInputAsync("peer_battle_request", new Payload
        {
            host_url = target,
            with_mini_game = false,
        }, pendingChallengeId);
    }

    private int SecondsRemaining(double deadline) => Math.Max(0,
        (int)Math.Ceiling(deadline - serverTime - (Time.realtimeSinceStartupAsDouble - receivedAt)));

    private static int Progress(MiniGame mini, string playerId) =>
        mini.players?.FirstOrDefault(player => player.player_id == playerId)?.next_input_index ?? 0;

    private string PlayerName(string playerId) =>
        battle?.players?.FirstOrDefault(player => player.player_id == playerId)?.name ?? "Player";

    private void Press(string button)
    {
        if (!touchTest || !Connected || battle == null)
            return;

        status = "";
        string inputId = null;
        var mini = battle.mini_game;
        if (mini?.phase == "start")
        {
            pendingIndex = Progress(mini, localPetId);
            pendingUntil = Time.realtimeSinceStartupAsDouble + 2;
            inputId = pendingInputId = Guid.NewGuid().ToString("N");
        }

        _ = SendInputAsync("button_event", new Payload { button = button, @event = "press" }, inputId);
    }

    private void BuildPanel()
    {
        font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        var panel = new GameObject("Battle panel", typeof(RectTransform), typeof(Image),
            typeof(VerticalLayoutGroup), typeof(ContentSizeFitter));
        var rect = (RectTransform)panel.transform;
        rect.SetParent(transform, false);
        rect.anchorMin = new Vector2(0.08f, 0);
        rect.anchorMax = new Vector2(0.92f, 0);
        rect.pivot = new Vector2(0.5f, 0);
        rect.anchoredPosition = new Vector2(0, 12);
        panel.GetComponent<ContentSizeFitter>().verticalFit = ContentSizeFitter.FitMode.PreferredSize;
        panel.GetComponent<Image>().color = new Color(0.19f, 0.15f, 0.22f, 0.96f);
        var layout = panel.GetComponent<VerticalLayoutGroup>();
        layout.padding = new RectOffset(16, 16, 12, 12);
        layout.spacing = 6;
        layout.childForceExpandHeight = false;

        heading = CreateText(rect, "Heading", 25, 30, FontStyle.Bold);
        details = CreateText(rect, "Battle details", 18, 50);
        feedback = CreateText(rect, "Connection feedback", 16, 26);

        addressField = CreateUrlInput(rect, "Local Pi URL", "Your Pi URL (ws://IP:8765)", serverUrl);
        peerAddressField = CreateUrlInput(rect, "Opponent Pi URL", "Host Pi URL (ws://IP:8765)",
            PlayerPrefs.GetString("Tamagotchi.PeerHostUrl", ""));

        connect = CreateButton(rect, "Connect", () =>
        {
            if (session != null)
                session.Cancel();
            else
            {
                serverUrl = addressField.text;
                _ = ConnectAsync();
            }
        });
        challenge = CreateButton(rect, "Challenge host Pi", Challenge);
        inputMode = CreateButton(rect, "Input: Pi buttons", () =>
        {
            if (pendingChallengeId == null)
            {
                touchTest = !touchTest;
                status = "";
            }
        });
        disconnect = CreateButton(rect, "Disconnect", () => session?.Cancel());

        var row = new GameObject("Battle controls", typeof(RectTransform), typeof(HorizontalLayoutGroup), typeof(LayoutElement));
        row.transform.SetParent(rect, false);
        row.GetComponent<LayoutElement>().preferredHeight = 48;
        controls = row.GetComponent<HorizontalLayoutGroup>();
        controls.spacing = 8;
        keys = new[]
        {
            CreateButton(row.transform, "A", () => Press("A")),
            CreateButton(row.transform, "B", () => Press("B")),
            CreateButton(row.transform, "C", () => Press("C")),
        };
    }

    private InputField CreateUrlInput(Transform parent, string name, string hint, string value)
    {
        var item = new GameObject(name, typeof(RectTransform), typeof(Image), typeof(InputField), typeof(LayoutElement));
        item.transform.SetParent(parent, false);
        item.GetComponent<LayoutElement>().preferredHeight = 40;
        var background = item.GetComponent<Image>();
        background.color = new Color(0.30f, 0.25f, 0.34f);

        var text = CreateText(item.transform, "URL", 18, 0);
        var placeholder = CreateText(item.transform, "Placeholder", 16, 0);
        placeholder.text = hint;
        placeholder.color = new Color(0.86f, 0.79f, 0.86f);
        foreach (var label in new[] { text, placeholder })
        {
            label.alignment = TextAnchor.MiddleLeft;
            label.rectTransform.offsetMin = new Vector2(8, 0);
            label.rectTransform.offsetMax = new Vector2(-8, 0);
        }

        var field = item.GetComponent<InputField>();
        field.textComponent = text;
        field.placeholder = placeholder;
        field.targetGraphic = background;
        field.contentType = InputField.ContentType.Standard;
        field.keyboardType = TouchScreenKeyboardType.URL;
        field.text = value;
        return field;
    }

    private Text CreateText(Transform parent, string name, int size, int height, FontStyle style = FontStyle.Normal)
    {
        var item = new GameObject(name, typeof(RectTransform), typeof(Text));
        item.transform.SetParent(parent, false);
        var text = item.GetComponent<Text>();
        text.font = font;
        text.fontStyle = style;
        text.fontSize = size;
        text.color = new Color(1f, 0.96f, 0.90f);
        text.alignment = TextAnchor.MiddleCenter;
        text.supportRichText = false;
        text.raycastTarget = false;
        if (height > 0)
            item.AddComponent<LayoutElement>().preferredHeight = height;
        else
        {
            text.rectTransform.anchorMin = Vector2.zero;
            text.rectTransform.anchorMax = Vector2.one;
            text.rectTransform.offsetMin = Vector2.zero;
            text.rectTransform.offsetMax = Vector2.zero;
        }
        return text;
    }

    private Button CreateButton(Transform parent, string caption, Action onClick)
    {
        var item = new GameObject(caption, typeof(RectTransform), typeof(Image), typeof(Button), typeof(LayoutElement));
        item.transform.SetParent(parent, false);
        item.GetComponent<Image>().color = new Color(0.49f, 0.32f, 0.45f);
        item.GetComponent<LayoutElement>().preferredHeight = 34;
        var button = item.GetComponent<Button>();
        button.targetGraphic = item.GetComponent<Image>();
        button.onClick.AddListener(() => onClick());
        CreateText(item.transform, "Caption", 18, 0).text = caption;
        return button;
    }

    private void Update()
    {
        if (pendingChallengeId != null && Time.realtimeSinceStartupAsDouble >= pendingChallengeUntil)
        {
            pendingChallengeId = null;
            status = "Host Pi did not start a battle. Check its URL and the two pet IDs.";
        }

        bool ready = Connected && battle == null;
        addressField.gameObject.SetActive(!Connected);
        peerAddressField.gameObject.SetActive(ready);
        connect.gameObject.SetActive(!Connected);
        challenge.gameObject.SetActive(ready);
        challenge.interactable = stateVersion >= 0 && pendingChallengeId == null;
        inputMode.gameObject.SetActive(ready);
        inputMode.interactable = pendingChallengeId == null;
        disconnect.gameObject.SetActive(ready);
        if (!Connected)
        {
            controls.gameObject.SetActive(false);
            heading.text = "Connect to your Pi";
            details.text = "Enter your own Raspberry Pi WebSocket URL.";
            connect.GetComponentInChildren<Text>().text = session == null ? "Connect" : "Cancel";
        }
        else if (battle == null)
        {
            controls.gameObject.SetActive(false);
            heading.text = "Ready for a battle";
            inputMode.GetComponentInChildren<Text>().text = touchTest ? "Input: Touch test" : "Input: Pi buttons";
            details.text = "Host waits here. On the guest phone, enter the host Pi URL.";
        }
        else
        {
            DrawBattle();
        }
        feedback.text = status ?? "";
    }

    private void DrawBattle()
    {
        var mini = battle.mini_game;
        if (mini?.phase == "start")
        {
            int remaining = SecondsRemaining(mini.deadline);
            heading.text = $"Fast fingers · {remaining}s";
            details.text = string.Join("   →   ", mini.sequence ?? Array.Empty<string>()) + "\n" +
                string.Join("     ", mini.players.Select(player => $"{PlayerName(player.player_id)} {player.next_input_index}/4"));
            DrawButtons("A", "B", "C", remaining > 0 &&
                (pendingInputId == null || Time.realtimeSinceStartupAsDouble >= pendingUntil));
        }
        else if (mini?.phase == "result")
        {
            controls.gameObject.SetActive(false);
            heading.text = mini.reason == "timeout" ? "Time's up" : $"{PlayerName(mini.winner_player_id)} wins";
            details.text = "Battle starts next";
        }
        else
        {
            bool choosing = battle.phase == "choosing";
            string title = battle.phase == "ended"
                ? (string.IsNullOrEmpty(battle.winner_player_id) ? "Battle drawn" : $"{PlayerName(battle.winner_player_id)} wins")
                : choosing ? $"Turn {battle.turn}   {SecondsRemaining(battle.deadline)}s" : $"Turn {battle.turn} result";
            heading.text = title;
            details.text = string.Join("     ", battle.players.Select(player => $"{player.name}  {player.hp} HP"));
            var player = battle.players.FirstOrDefault(item => item.player_id == localPetId);
            if (choosing && player != null)
            {
                if (!touchTest)
                    details.text += player.has_chosen ? "\nMove selected" : "\nPi buttons: A Attack / B Defend / C Skill";
                DrawButtons("A  Attack", "B  Defend", "C  Skill", !player.has_chosen && SecondsRemaining(battle.deadline) > 0,
                    player.skill_available);
            }
            else
                controls.gameObject.SetActive(false);
        }
    }

    private void DrawButtons(string a, string b, string c, bool enabled, bool skillAvailable = true)
    {
        controls.gameObject.SetActive(touchTest);
        keys[0].GetComponentInChildren<Text>().text = a;
        keys[1].GetComponentInChildren<Text>().text = b;
        keys[2].GetComponentInChildren<Text>().text = c;
        keys[0].interactable = keys[1].interactable = enabled;
        keys[2].interactable = enabled && skillAvailable;
    }
}
