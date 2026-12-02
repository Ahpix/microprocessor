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

    public CatEmotion CurrentEmotion { get; private set; } = CatEmotion.None;

    private void Start()
    {
        // 평소에는 뜨지 않도록 초기화
        SetEmotion(CatEmotion.None);
    }

    private void Update()
    {
        // TODO: 추후 배고픔/졸림/놀이 주기 타이머 또는 라즈베리파이 상태 체크 로직 추가
    }

    /// <summary>
    /// 고양이 머리 위 이모티콘을 변경하거나 숨깁니다.
    /// 추후 GameManager나 라즈베리파이 통신 모듈에서 이 함수만 호출하면 됩니다.
    /// </summary>
    public void SetEmotion(CatEmotion emotion)
    {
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

            case CatEmotion.None:
            default:
                emotionRenderer.sprite = null;
                emotionRenderer.enabled = false;
                break;
        }
    }

    // --- 아래는 주기 구현 전 동작 확인용 테스트 함수 ---
    [ContextMenu("테스트: 배고픔 표시")]
    public void TestHungry() => SetEmotion(CatEmotion.Hungry);

    [ContextMenu("테스트: 졸림 표시")]
    public void TestSleepy() => SetEmotion(CatEmotion.Sleepy);

    [ContextMenu("테스트: 놀아줘야함 표시")]
    public void TestPlay() => SetEmotion(CatEmotion.Play);

    [ContextMenu("테스트: 이모티콘 숨기기")]
    public void ClearEmotion() => SetEmotion(CatEmotion.None);
}