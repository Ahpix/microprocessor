
using UnityEngine;
using System.Collections;

public class CatAnimation : MonoBehaviour
{
    private Animator animator;

    private bool isSleeping = false;
    private bool isBusy = false;
    private bool serverControlled;
    private Coroutine careAction;

    public void UseServerState() => serverControlled = true;

    private string[] randomActions =
    {
        "Lay",
        "Licking",
        "Sitting",
        "Sleep"
    };

    void Start()
    {
        animator = GetComponent<Animator>();

        if (animator == null)
        {
            Debug.LogError("Animator not found!");
            return;
        }

        if (!serverControlled)
        {
            StartCoroutine(AutoWalk());
            StartCoroutine(RandomIdleActions());
        }
    }

    // Random walking
    IEnumerator AutoWalk()
    {
        while (true)
        {
            yield return new WaitForSeconds(
                Random.Range(30f, 40f)
            );

            if (!isSleeping && !isBusy)
            {
                isBusy = true;

                animator.SetBool("IsWalking", true);

                yield return new WaitForSeconds(
                    Random.Range(2f, 4f)
                );

                animator.SetBool("IsWalking", false);

                isBusy = false;
            }
        }
    }

    // Random idle animations
    IEnumerator RandomIdleActions()
    {
        while (true)
        {
            yield return new WaitForSeconds(
                Random.Range(30f, 40f)
            );

            if (!isSleeping && !isBusy)
            {
                isBusy = true;

                string action = randomActions[
                    Random.Range(0, randomActions.Length)
                ];

                animator.SetTrigger(action);

                if (action == "Sleep")
                {
                    isSleeping = true;

                    yield return new WaitForSeconds(12f);

                    animator.SetTrigger("Wake Up");

                    yield return new WaitForSeconds(1f);

                    isSleeping = false;
                }
                else
                {
                    yield return new WaitForSeconds(
                        Random.Range(4f, 6f)
                    );
                }

                isBusy = false;
            }
        }
    }

    // Eat button
    public void Eat()
    {
        if (isSleeping || (isBusy && !serverControlled)) return;
        StopCareAction();
        careAction = StartCoroutine(PlayAction(false));
    }

    // Sleep button
    public void Sleep()
    {
        if (isSleeping || (isBusy && !serverControlled)) return;
        StopCareAction();
        isSleeping = true;
        animator.ResetTrigger("Eat");
        animator.ResetTrigger("Wake Up");
        if (serverControlled)
            animator.Play("cat_sleep", 0, 0f);
        else
            animator.SetTrigger("Sleep");
    }

    // Wake up button
    public void WakeUp()
    {
        if (!isSleeping) return;

        isSleeping = false;
        animator.ResetTrigger("Sleep");
        animator.SetTrigger("Wake Up");
    }

    // Play button
    public void Play()
    {
        if (isSleeping || (isBusy && !serverControlled)) return;
        StopCareAction();
        careAction = StartCoroutine(PlayAction(true));
    }

    private void StopCareAction()
    {
        if (careAction == null)
            return;

        StopCoroutine(careAction);
        careAction = null;
        animator.SetBool("IsWalking", false);
        isBusy = false;
    }

    private IEnumerator PlayAction(bool walk)
    {
        isBusy = true;
        if (walk)
            animator.SetBool("IsWalking", true);
        else
            animator.SetTrigger("Eat");

        yield return new WaitForSeconds(walk ? 2f : 3f);

        animator.SetBool("IsWalking", false);
        isBusy = false;
        careAction = null;
    }
}
