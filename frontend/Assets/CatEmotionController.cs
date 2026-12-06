using UnityEngine;

public enum CatEmotion
{
    None,
    Hungry, // 배고픔 (물고기)
    Sleepy, // 졸림 (Zzz)
    Play    // 놀아줘야함 (하트)
}

public class CatEmotionController : MonoBehaviour
{
    [Header("말풍선 렌더러")]
    [SerializeField] private SpriteRenderer emotionRenderer;

    [Header("이모티콘 스프라이트")]
    [SerializeField] private Sprite hungrySprite;
    [SerializeField] private Sprite sleepySprite;
    [SerializeField] private Sprite playSprite;

    [Header("해소 후 휴식 시간 (초) - 이 시간 동안은 아무 이모지도 안 뜸")]
    [SerializeField] private float calmMinDuration = 8f;
    [SerializeField] private float calmMaxDuration = 14f;

    [Header("배고픔 발생 주기 (초)")]
    [SerializeField] private float hungryMinInterval = 15f;
    [SerializeField] private float hungryMaxInterval = 25f;

    [Header("놀아줘야함 발생 주기 (초)")]
    [SerializeField] private float playMinInterval = 22f;
    [SerializeField] private float playMaxInterval = 35f;

    [Header("졸림 발생 주기 (초)")]
    [SerializeField] private float sleepyMinInterval = 30f;
    [SerializeField] private float sleepyMaxInterval = 45f;

    public CatEmotion CurrentEmotion { get; private set; } = CatEmotion.None;

    private float calmCooldownTimer;
    private float hungryTimer;
    private float playTimer;
    private float sleepyTimer;

    private void Start()
    {
        // 시작 시 머리 위를 비워두고 첫 이모지가 약 10~20초 내에 자연스럽게 뜨도록 초기화
        HideBubble();
        hungryTimer = GetRandomRange(hungryMinInterval * 0.7f, hungryMaxInterval * 0.8f);
        playTimer = GetRandomRange(playMinInterval, playMaxInterval);
        sleepyTimer = GetRandomRange(sleepyMinInterval, sleepyMaxInterval);
        calmCooldownTimer = 0f;
    }

    private void Update()
    {
        // 1. 이미 이모지가 떠 있으면 모든 타이머를 일시정지하여 절대 겹치지 않게 함
        if (CurrentEmotion != CatEmotion.None)
            return;

        // 2. 직전 욕구를 해소한 직후라면 휴식 시간 동안 대기
        if (calmCooldownTimer > 0f)
        {
            calmCooldownTimer -= Time.deltaTime;
            return;
        }

        // 3. 평온한 상태에서 세 욕구의 타이머가 독립적으로 진행
        hungryTimer -= Time.deltaTime;
        playTimer -= Time.deltaTime;
        sleepyTimer -= Time.deltaTime;

        // 4. 주기가 먼저 도달한 욕구 하나만 표시
        if (hungryTimer <= 0f)
        {
            SetEmotion(CatEmotion.Hungry);
        }
        else if (playTimer <= 0f)
        {
            SetEmotion(CatEmotion.Play);
        }
        else if (sleepyTimer <= 0f)
        {
            SetEmotion(CatEmotion.Sleepy);
        }
    }

    private float GetRandomRange(float min, float max)
    {
        float safeMin = Mathf.Max(1f, min);
        float safeMax = Mathf.Max(safeMin, max);
        return Random.Range(safeMin, safeMax);
    }

    private void ResetTimerFor(CatEmotion emotion)
    {
        switch (emotion)
        {
            case CatEmotion.Hungry:
                hungryTimer = GetRandomRange(hungryMinInterval, hungryMaxInterval);
                break;
            case CatEmotion.Play:
                playTimer = GetRandomRange(playMinInterval, playMaxInterval);
                break;
            case CatEmotion.Sleepy:
                sleepyTimer = GetRandomRange(sleepyMinInterval, sleepyMaxInterval);
                break;
        }
    }

    private void HideBubble()
    {
        CurrentEmotion = CatEmotion.None;
        if (emotionRenderer != null)
        {
            emotionRenderer.sprite = null;
            emotionRenderer.enabled = false;
        }
    }

    /// <summary>
    /// 고양이 머리 위 이모티콘을 변경하거나 숨깁니다.
    /// </summary>
    public void SetEmotion(CatEmotion emotion)
    {
        if (emotion == CatEmotion.None)
        {
            if (CurrentEmotion != CatEmotion.None)
            {
                ResetTimerFor(CurrentEmotion);
                calmCooldownTimer = GetRandomRange(calmMinDuration, calmMaxDuration);
            }
            HideBubble();
            return;
        }

        CurrentEmotion = emotion;

        switch (emotion)
        {
            case CatEmotion.Hungry:
                emotionRenderer.sprite = hungrySprite;
                emotionRenderer.enabled = true;
                break;

            case CatEmotion.Sleepy:
                emotionRenderer.sprite = sleepySprite;
                emotionRenderer.enabled = true;
                break;

            case CatEmotion.Play:
                emotionRenderer.sprite = playSprite;
                emotionRenderer.enabled = true;
                break;
        }
    }

    // ==========================================
    // UI 버튼 OnClick() 이벤트 연결용 함수
    // ==========================================

    public void OnClickFeed()
    {
        if (CurrentEmotion == CatEmotion.Hungry)
        {
            SetEmotion(CatEmotion.None);
            Debug.Log("밥주기 완료! 배고픔 해소");
        }
    }

    public void OnClickSleep()
    {
        if (CurrentEmotion == CatEmotion.Sleepy)
        {
            SetEmotion(CatEmotion.None);
            Debug.Log("재우기 완료! 졸림 해소");
        }
    }

    public void OnClickPlay()
    {
        if (CurrentEmotion == CatEmotion.Play)
        {
            SetEmotion(CatEmotion.None);
            Debug.Log("놀아주기 완료! 심심함 해소");
        }
    }

    // --- 인스펙터 우클릭 테스트용 ---
    [ContextMenu("테스트: 배고픔 표시")]
    public void TestHungry() => SetEmotion(CatEmotion.Hungry);

    [ContextMenu("테스트: 졸림 표시")]
    public void TestSleepy() => SetEmotion(CatEmotion.Sleepy);

    [ContextMenu("테스트: 놀아줘야함 표시")]
    public void TestPlay() => SetEmotion(CatEmotion.Play);

    [ContextMenu("테스트: 이모티콘 숨기기")]
    public void ClearEmotion() => SetEmotion(CatEmotion.None);
}